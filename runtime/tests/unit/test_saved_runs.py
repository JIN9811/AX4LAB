"""Restoring a run is a local operation and must never dispatch work."""
import asyncio
from types import SimpleNamespace as NS
import json

import pytest
from app import saved_runs as sr
from experiments.specimen_queue import Queue
from orchestrator.approval_binding import fingerprint, graph_config_digest
from orchestrator.state import OrchestratorState, Stage


def controller(tmp_path, rid="run-A"):
    root = tmp_path / "runs"
    state = OrchestratorState(run_id=rid, experiment_id="exp", stage="specimen",
                              mode="live", is_paused=True, current_experiment_spec={"specimen_id": "part"})
    paths = NS(memory_root=tmp_path / "memory")
    graph = NS(model_dump=lambda **kw: {"route": "current"})
    c = NS(_state=state, _deps=NS(run_root=root, agent_context=NS(paths=paths)), _paths=paths,
           _active_graph_config=lambda: graph, _planning_request_lock=asyncio.Lock(),
           _error_resume_lock=asyncio.Lock(), _admitting_execution=False, _planning_handoff_active=lambda: False,
           _active_safety_sources=lambda: {}, _run_task=None)
    c.snapshot = lambda: {"state": c._state.model_dump(mode="json"), "is_running": False}
    path = root / rid / "live_planning_transcript.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text('{"role":"operator"}\n')
    c.planning_snapshot = lambda: dict(planning_session_id=rid, transcript_path=str(path),
                                      state={"run_id": rid}, is_planning_busy=False)
    route = {"printer": "printer-A", "station": "A"}
    plan = {"limit": 7, "width": 2, "routes": [route]}
    queue = Queue(paths.memory_root, state, plan)
    queue.reserve(state.current_experiment_spec, route, {})
    queue.move(1, "printing")
    review = dict(series=queue.key, boundary="original", graph=graph_config_digest(graph),
                  inputs={"schedule": plan}, devices="v1")
    with queue.transaction() as db:
        db.execute("CREATE TABLE workcell_reviews (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        db.execute("INSERT INTO workcell_reviews VALUES (?,?)", (fingerprint(review), json.dumps(review)))
    state.run_metadata = dict(
        orchestrator_planning_boundary=dict(key="original", workcell_review_required=True,
                                            workcell_review_id=fingerprint(review)),
        specimen_pipeline=dict(limit=7, items=[dict(ordinal=1, status="printing", specimen_id="part")]),
        _planning_resume_context=dict(kind="planning_cycle_series", cycle_index=1, total_cycles=7,
                                      current_spec=state.current_experiment_spec, design_constraints={}))
    return c, queue


def idle(c):
    c._state = OrchestratorState(run_id="new", experiment_id="idle", stage=Stage.IDLE)
    c._run_workcell = ("original", {"old": True})
    c._rs_startup_permit = "expired"


def test_latest_consumed_never_falls_back(tmp_path):
    c, _ = controller(tmp_path)
    folder = c._deps.run_root / "run-A/recovery"
    folder.mkdir()
    for name in ("qm_result.json", "qm_disposal.claim", "printer_wait.json"):
        (folder / name).touch()
    (c._deps.run_root / "alias").symlink_to(folder.parent)
    assert sr.catalog(c) == []
    for rid in ("alias", "../run-A", "run-A"):
        with pytest.raises((ValueError, OSError)):
            sr.selection(c._deps.run_root, rid)


@pytest.mark.asyncio
async def test_resume_original_queue_only_after_review(tmp_path, monkeypatch):
    c, _ = controller(tmp_path)
    sr.capture(c)
    original = c._state
    idle(c)
    item, = sr.catalog(c)
    assert item["kind"] == "queue" and item["run_id"] == "run-A"
    detail = await sr.inspect_run(c, "run-A")
    assert detail["can_restore"] and detail["total_cycles"] == 7
    assert "transcript_path" not in json.dumps(detail)
    monkeypatch.setattr(sr, "install_session", lambda controller, saved, plan: setattr(controller, "_state", saved))
    result = await sr.restore(c, "run-A", detail["version"])
    assert result["actuation_performed"] is False and c._state == original and c._state.is_paused
    assert not c._run_workcell and not c._rs_startup_permit
    with pytest.raises(ValueError):
        await sr.restore(c, "run-A", detail["version"])


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["corrupt", "transcript", "queue", "version", "safety", "busy", "graph"])
async def test_reject_changed_or_busy(tmp_path, fault):
    c, queue = controller(tmp_path)
    sr.capture(c)
    idle(c)
    folder = c._deps.run_root / "run-A"
    token = (await sr.inspect_run(c, "run-A"))["version"]
    if fault == "corrupt":
        (folder / "recovery/queue.json").write_text("{}")
    if fault == "transcript":
        (folder / "live_planning_transcript.jsonl").write_text("{}")
    if fault == "queue":
        queue.move(1, "ready")
    if fault == "version":
        token = "0"*64
    if fault == "safety":
        c._state.safe_stop_requested = True
    if fault == "busy":
        c._admitting_execution = True
    if fault == "graph":
        c._active_graph_config = lambda: NS(model_dump=lambda **kw: {"other": True})
    with pytest.raises((ValueError, KeyError)):
        await sr.restore(c, "run-A", token)
    assert c._state.stage == Stage.IDLE


@pytest.mark.parametrize("fault", ["running", "unsafe", "dispatch", "unbound", "wrong_cycles"])
def test_never_capture_unknown_effects(tmp_path, fault):
    c, queue = controller(tmp_path)
    if fault == "running":
        c.snapshot = lambda: {"is_running": True}
    if fault == "unsafe":
        c._state.emergency_stop_requested = True
    if fault == "unbound":
        c._state.run_metadata.pop("orchestrator_planning_boundary")
    if fault == "wrong_cycles":
        c._state.run_metadata["_planning_resume_context"]["total_cycles"] = 1
    if fault == "dispatch":
        with queue.transaction() as db:
            db.execute("UPDATE specimen_pipeline SET status='testing'")
    sr.capture(c)
    assert sr.catalog(c) == []


@pytest.mark.asyncio
async def test_capture_from_handoff_and_reopen(tmp_path):
    from app.control.handoff import PlanningHandoff
    c, _ = controller(tmp_path)
    task = asyncio.create_task(asyncio.sleep(0))
    PlanningHandoff._set_planning_handoff_task(c, task)
    await task
    await asyncio.sleep(0)
    assert c._planning_handoff_task is None
    assert sr.catalog(c)[0]["run_id"] == "run-A"


@pytest.mark.asyncio
async def test_no_retired_task_snapshot(tmp_path):
    from app.control.handoff import PlanningHandoff
    c, _ = controller(tmp_path)
    task = asyncio.create_task(asyncio.sleep(0))
    PlanningHandoff._set_planning_handoff_task(c, task)
    c._planning_handoff_task = None
    await task
    await asyncio.sleep(0)
    assert not sr.catalog(c)


@pytest.mark.asyncio
async def test_robot_status_read_only(monkeypatch):
    from device_bridges.lerobot import saved_runs as bridge
    requests = []
    async def fetch(*args):
        requests.append(args)
        return dict(active_run=None, backend=dict(connected=False, ready=False, busy=False))
    monkeypatch.setattr(bridge, "_request", fetch)
    assert await sr.robot_ready() is False
    assert requests == [("GET", "/status", "physical")]


@pytest.mark.parametrize("stage",["design","specimen","vision","manipulation","equipment","analysis","knowledge","bo"])
def test_live_cursor_survives_process_exit_and_never_reissues(tmp_path,stage):
    from orchestrator.step_receipt import StepReceipt
    c,_=controller(tmp_path)
    c._state.stage=Stage(stage)
    run=c._deps.run_root/c._state.run_id
    r=StepReceipt(c._state,stage,None,run)
    r._record("running")
    idle(c)
    entry,=sr.catalog(c)
    assert entry["kind"]=="interrupted"
    check=sr.interrupted(c,run)
    assert check["progress"]["status"]=="running"
    assert check["progress"]["step_id"]==r.row["id"]
    assert not check["held"] and not check["can_restore"]
    with pytest.raises((ValueError,OSError)):
        sr.selection(c._deps.run_root,run.name)


@pytest.mark.asyncio
async def test_new_unfinished_step_cannot_erase_completed_physical_result(tmp_path):
    from orchestrator.step_receipt import StepReceipt,retain_progress
    c,_=controller(tmp_path)
    s=c._state
    run=c._deps.run_root/s.run_id
    s.stage=Stage.EQUIPMENT
    first=StepReceipt(s,"equipment",None,run)
    first.row["operation"]="measure"
    first._record("running")
    first.end("completed")
    s.stage=Stage.MANIPULATION
    retain_progress(s,run,"transition")
    assert sr.progress(run)["stage"]=="manipulation"
    second=StepReceipt(s,"manipulation",None,run)
    second.row["operation"]="remove"
    second._record("running")
    second.end()
    retain_progress(s,run,"cancelled")
    idle(c)
    row=await sr.inspect_run(c,run.name)
    assert row["progress"]["last_completed"]=="measure"
    assert row["progress"]["operation"]=="remove"
    assert row["progress"]["status"]=="unknown"
    assert row["progress"]["phase"]=="cancelled"
    assert not row["can_restore"] and not row["held"]
    assert (run/"runtime/live-progress.json").stat().st_mode & 0o777 == 0o600
    original=(run/"workcell.jsonl").read_bytes()
    with pytest.raises((ValueError,OSError)):
        await sr.restore(c,run.name,"0"*64)
    assert original==(run/"workcell.jsonl").read_bytes()


def test_other_specimen_does_not_inherit_completion(tmp_path):
    from orchestrator.step_receipt import StepReceipt
    c,_=controller(tmp_path)
    s=c._state
    run=c._deps.run_root/s.run_id
    StepReceipt(s,"vision",None,run).end("completed")
    s.current_experiment_spec["specimen_id"]="different"
    StepReceipt(s,"manipulation",None,run)._record("running")
    assert sr.progress(run)["last_completed"] is None


def test_safety_stop_is_not_an_interrupted_run_offer(tmp_path):
    from orchestrator.step_receipt import StepReceipt,retain_progress
    c,_=controller(tmp_path)
    run=c._deps.run_root/c._state.run_id
    StepReceipt(c._state,"vision",None,run)._record("running")
    c._state.emergency_stop_requested=True
    retain_progress(c._state,run,"cancelled")
    idle(c)
    assert sr.catalog(c)==[]


@pytest.mark.asyncio
async def test_cancelled_owner_gives_existing_checkpoint_writer_a_chance(tmp_path,monkeypatch):
    from app.control.handoff import PlanningHandoff
    c,_=controller(tmp_path)
    seen=[]
    monkeypatch.setattr(sr,"capture",lambda obj:seen.append(obj._state.run_id))
    for stopped in (False,True):
        c._state.stop_requested=stopped
        task=asyncio.create_task(asyncio.sleep(30))
        PlanningHandoff._set_planning_handoff_task(c,task)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
    assert seen==["run-A"]


@pytest.mark.parametrize("change", ["confirmed","wrong_loop","wrong_specimen","unknown","not_ended"])
def test_crash_between_device_commit_and_agent_commit(tmp_path, change):
    from orchestrator.step_receipt import StepReceipt
    from experiments.workcell import Workcell
    c,_=controller(tmp_path)
    state=c._state
    run=c._deps.run_root/state.run_id
    state.stage=Stage.EQUIPMENT
    r=StepReceipt(state,"equipment",None,run)
    r.row["operation"]="measure"
    r._record("running")
    store=Workcell(c._deps.agent_context.paths.memory_root)
    owner=json.dumps([state.run_id, 1 if change=="wrong_loop" else 0,
                      "other" if change=="wrong_specimen" else "part"])
    with store.transaction() as db:
        store._schema(db)
        db.execute("INSERT INTO cell_steps(id,owner,operation,status,session,ended) VALUES(?,?,?,?,?,?)",
                    (r.row["id"],owner,"measure","unknown" if change=="unknown" else "completed",
                     "same",None if change=="not_ended" else "now"))
    idle(c)
    body=sr.interrupted(c,run)
    assert body['progress']['status']=='running' and not body['can_restore']
    assert bool(body["progress"].get("reconciled")) == (change=="confirmed")
    if change=="confirmed":
        assert body['progress']['last_completed']=='measure'
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM cell_steps").fetchone()[0]==1


@pytest.mark.asyncio
async def test_cancelled_step_and_used_checkpoint_never_go_back_to_an_old_printer(tmp_path):
    from orchestrator.step_receipt import StepReceipt
    c,_=controller(tmp_path)
    run=c._deps.run_root/c._state.run_id
    receipt=StepReceipt(c._state,"manipulation",None,run)
    receipt.row["operation"]="remove"
    receipt._record("running")
    folder=run/"recovery"
    folder.mkdir()
    (folder/"printer_wait.json").touch()
    (folder/"qm_disposal.claim").touch()
    idle(c)
    row=await sr.inspect_run(c,run.name)
    assert row["kind"]=="interrupted" and not row["can_restore"]
    assert row["progress"]["operation"]=="remove"
    with pytest.raises(ValueError):
        await sr.restore(c,run.name,"0"*64)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["steady", "resolved", "replaced", "busy", "stop", "wrong_step", "different_run", "resume"])
async def test_paused_workcell_followup_without_a_client(tmp_path, monkeypatch, change):
    from agents.core.orchestrator import error_recovery
    from orchestrator.step_receipt import StepReceipt
    c, _ = controller(tmp_path)
    c._deps.agent_registry = object()
    state = c._state
    state.stage = Stage.MANIPULATION
    task = StepReceipt(state, "manipulation", None, c._deps.run_root / state.run_id)
    task.row["operation"] = "remove"
    task._record("unknown")
    sent, inspected = [], []

    async def inspect(ctx, s, registry):
        inspected.append(s.run_id)
        if len(inspected) == 2:
            if change == "replaced":
                c._state = s.model_copy(deep=True)
            if change == "resume":
                s.is_paused = False
        return dict(manipulation_agent=dict(ready=change=="resolved" and len(inspected)==2,
                                           next_action="verify_controller_feedback", private="secret"))

    async def emit(event):
        assert event["type"] == "run.observed" and event["payload"]["presentation_only"]
        sent.append(event["payload"])
    c._broadcast_event = emit
    monkeypatch.setattr(error_recovery, "inspect_owners", inspect)
    prior = c._waiting_observation = await sr._observe_wait(c, None)
    assert sr._latest_wait(c)["checks"] == 1 and len(sent)==1 and "secret" not in json.dumps(sent)
    if change=="stop":
        state.safe_stop_requested=True
    if change=="wrong_step":
        state.run_metadata["workcell"]["id"]="other"
    if change=="different_run":
        state.run_metadata["workcell"]["run_id"]="other"
    if change=="busy":
        c._admitting_execution=True
    c._waiting_observation=await sr._observe_wait(c,prior)
    if change in {"steady","resolved"}:
        assert sr._latest_wait(c)["checks"] == 2 and len(sent) == 1 + (change=="resolved")
        assert len(inspected)==2
        assert state.run_metadata["workcell"]["status"]=="unknown"
    else:
        assert not sr._latest_wait(c) and len(sent)==1
        assert len(inspected)==(2 if change in {"replaced","resume"} else 1)


@pytest.mark.asyncio
async def test_paused_watch_shutdown_does_not_resume(tmp_path,monkeypatch):
    c,_ = controller(tmp_path)
    started = asyncio.Event()
    async def inspect(ctrl, prior):
        started.set()
        await asyncio.sleep(60)
    monkeypatch.setattr(sr, "_observe_wait",inspect)
    task = asyncio.create_task(sr._watch_waiting(c))
    await asyncio.wait_for(started.wait(),1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert c._state.is_paused


@pytest.mark.parametrize("suffix", [b'{"step":', b'{"step":\n', b'{"step":"bad"}\n'])
def test_torn_tail_displays_last_durable_line_but_never_accepts_corrupt_records(tmp_path,suffix):
    from orchestrator.step_receipt import StepReceipt
    c,_ = controller(tmp_path)
    s=c._state
    run=c._deps.run_root/s.run_id
    r=StepReceipt(s,"equipment",None,run)
    r.row["operation"]="measure"
    r._record("running")
    r.end("completed")
    with (run/"workcell.jsonl").open("ab") as f:
        f.write(suffix)
    idle(c)
    item=sr.interrupted(c,run)
    if suffix.endswith(b"\n"):
        assert item is None
    else:
        assert item["progress"]["last_completed"]=="measure"
        assert item["progress"]["partial_tail"] and item["progress"]["status"]=="unknown"
        assert not item["can_restore"] and not item["held"]


@pytest.mark.asyncio
async def test_observer_installed_and_cancelled_at_app_shutdown(tmp_path):
    from fastapi import FastAPI
    c,_ = controller(tmp_path)
    app=FastAPI()
    sr.install(app, NS(controller=c))
    async with app.router.lifespan_context(app):
        task=app.state.paused_run_observer
        assert not task.done()
        await asyncio.sleep(0)
    assert task.cancelled()
