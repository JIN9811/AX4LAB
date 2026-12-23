"""Exercise durable release and the controller boundary. No device commands."""
import asyncio
import hashlib
import json
from types import SimpleNamespace as NS

import pytest

from app import saved_runs
from app import workcell_release as release
from app.control.handoff import PlanningHandoff
from device_bridges.lerobot import saved_runs as console
from experiments.workcell import Workcell, Busy
from orchestrator.state import OrchestratorState, Stage


@pytest.fixture
def unit(tmp_path, handoff_no_external):
    memory = tmp_path / "memory"
    cell = Workcell(memory)
    spec = dict(specimen_id="a", experiment_devices={"robot": "rs", "utm": "utm"},
                cas_scale={"profile_id": "cas"})
    s = OrchestratorState(run_id="r_1", experiment_id="experiment", mode="live",
                          stage="manipulation", current_experiment_spec=spec)
    c = NS(_state=s, _deps=NS(run_root=tmp_path/"runs", agent_context=NS(paths=NS(memory_root=memory))))
    ticket = cell.begin(s, "manipulation")
    s.run_metadata["workcell"] = dict(ticket)
    return c, s, cell, ticket


def terminal(unit):
    c, s, cell, ticket = unit
    cell.finish(ticket, "completed")
    s.stage = Stage.ERROR
    return c, s, cell


@pytest.mark.parametrize("mode", ["waiting", "pending", "retry_prepared", "retrying", "reviewing",
                                  "running", "pause", "approval", "safe_stop", "estop", "checkpoint"])
def test_recovery_keeps_ownership(unit, mode):
    c, s, cell = terminal(unit)
    if mode == "pause":
        s.is_paused = True
    elif mode == "approval":
        s.run_metadata["approval_blocked_stage"] = "manipulation"
    elif mode == "safe_stop":
        s.safe_stop_requested = True
    elif mode == "estop":
        s.emergency_stop_requested = True
    elif mode == "checkpoint":
        path = c._deps.run_root / s.run_id / "recovery/queue.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
        path.chmod(0o600)
    else:
        s.run_metadata["guardian_recovery_wait"] = dict(status=mode, run_id=s.run_id, loop_id=0)
    held = cell.occupied()
    release.finish(c, failed=True)
    assert cell.occupied() == held and not cell.closures()


@pytest.mark.parametrize("mode", ["abandon", "exhausted", "failed", "unrecoverable", "fatal", "stop"])
def test_only_terminal_run_released(unit, mode):
    c, s, cell = terminal(unit)
    s.run_metadata["guardian_recovery_wait"] = dict(status="waiting", run_id=s.run_id)
    s.is_paused = True
    release.finish(c)
    assert cell.occupied()
    if mode == "stop":
        s.is_paused, s.stop_requested, s.stage = False, True, Stage.COMPLETE
        s.run_metadata["guardian_recovery_wait"]["status"] = "resolved"
    elif mode == "fatal":
        s.run_metadata.pop("guardian_recovery_wait")
        s.run_metadata["latest_terminal_error"] = dict(run_id=s.run_id, category="retry_exhausted_agent_exception")
        s.emergency_stop_requested = True
    elif mode != "abandon":
        s.run_metadata["guardian_recovery_wait"]["status"] = mode
    with cell.transaction() as db:
        db.executemany("INSERT INTO cell_owners(resource,owner) VALUES(?,?)",
                       [("other", json.dumps(["rx1",0,"a"])), ("manual-resource", "manual:abc")])
    release.finish(c, abandoned=mode == "abandon")
    assert cell.occupied() == ["manual-resource", "other"]
    assert not cell.closures(pending=True)
    with pytest.raises(Busy, match="RUN_ENDED"):
        cell.begin(s, "equipment")
    with cell.transaction() as db:
        assert db.execute("SELECT status FROM cell_steps").fetchone()[0] == "completed"
        assert db.execute("SELECT count(*) FROM cell_run_ends").fetchone()[0] == 1
    # A delayed callback cannot release the new holder, even after a process restart.
    s.run_id = "r_11"
    cell.begin(s, "equipment")
    before = cell.occupied()
    Workcell(cell.path.parent).close_if_idle("r_1")
    assert cell.occupied() == before


@pytest.mark.asyncio
async def test_only_terminal_handoff_closes(unit, monkeypatch):
    c, s, cell = terminal(unit)
    monkeypatch.setattr(saved_runs, "capture", lambda ctrl: None)
    async def done():
        return {"ok": False, "decision": "error"}
    for status in ("waiting", "failed"):
        s.run_metadata["guardian_recovery_wait"] = dict(status=status,run_id=s.run_id)
        task = asyncio.create_task(done())
        PlanningHandoff._set_planning_handoff_task(c,task)
        await task
        await asyncio.sleep(0)
        assert bool(cell.occupied()) == (status == "waiting")


@pytest.mark.asyncio
async def test_active_retains_until_end_and_manual_call_returns(unit):
    c, s, cell, ticket = unit
    release.finish(c, abandoned=True)
    assert cell.occupied() and cell.closures(pending=True)
    cell.finish(ticket, "completed")
    with cell.transaction() as db:
        db.execute("CREATE TABLE manual_actions(owner TEXT)")
        db.execute("INSERT INTO manual_actions VALUES ('operator')")
    await release.reconcile(c)
    assert cell.occupied()
    with cell.transaction() as db:
        db.execute("DELETE FROM manual_actions")
    await release.reconcile(c)
    assert not cell.occupied() and not cell.closures(pending=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["active", "busy", "session", "task", "owner", "offline",
                                    "no_finish", "another_receipt", "missing", "stale", "failed"])
async def test_unknown_uses_exact_terminal_receipt(unit, monkeypatch, change):
    c,s,cell,ticket = unit
    cell.finish(ticket, "unknown", session="arm-session")
    s.stage = Stage.ERROR
    research = dict(run_id=s.run_id, loop_id="loop-0", experiment_id=s.experiment_id,
                    specimen_id="a",target="physical")
    job = dict(id="job_a", task_id="task", revision=2, mode="planning", status="FAILED",
               finished_at="2026-01-01", execution_target="physical", research=research,
               plan_only=False, xml_sha256="c"*64)
    if change != "missing":
        s.run_metadata["mtc_execution"] = dict(robot_run_id=job["id"], receipt=job)
    if change == "stale":
        s.run_metadata["workcell"]["id"] = "prior"
    release.finish(c)
    assert cell.occupied() and cell.closures(pending=True)
    async def fetch(method, path, target):
        assert method == "GET" and target == "physical"
        if change == "offline":
            raise TimeoutError
        if path == "/status":
            return dict(active_run="another" if change == "active" else None,
                        backend=dict(busy=change == "busy",connected=True,mode="planning",environment="physical"))
        assert path == "/runs/job_a"
        overrides = dict(owner={"research":dict(research,run_id="another")},
                         task={"revision":1},session={"id":"other"},no_finish={"finished_at":None},
                         another_receipt={"status":"RUNNING"})
        return {**job, **overrides.get(change,{})}
    monkeypatch.setattr(console,"_request",fetch)
    await release.reconcile(c)
    assert bool(cell.occupied()) == (change != "failed")
    with cell.transaction() as db:
        assert db.execute("SELECT status FROM cell_steps").fetchone()[0] == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["completed","corrupt","other","no_archive"])
async def test_import_explicit_abandonment_only(unit, condition):
    c,s,cell = terminal(unit)
    run = c._deps.run_root / s.run_id
    folder = run/"archive/abandoned"
    folder.joinpath("recovery").mkdir(parents=True)
    doc = json.dumps({"body":{"snapshot":{"state":s.model_dump(mode="json")}}}).encode()
    (folder/"recovery/previous.json").write_bytes(doc)
    if condition != "no_archive":
        (folder/"disposition.json").write_text(json.dumps(dict(disposition="abandoned",
            run_id="other" if condition=="other" else s.run_id,
            recovery_archive="archive/abandoned/recovery",specimen="a",
            held_checkpoint="invalid" if condition=="corrupt" else hashlib.sha256(doc).hexdigest(),
            last_progress=dict(step_id=s.run_metadata["workcell"]["id"]))))
    c._state=NS(run_id="new_run")
    await release.reconcile(c)
    await release.reconcile(c)
    assert bool(cell.occupied()) == (condition != "completed")
    assert (folder/"recovery/previous.json").read_bytes() == doc


@pytest.mark.asyncio
async def test_wait_for_real_printer_end_never_replay_or_release_another(unit):
    c, s, cell = terminal(unit)
    a=dict(run_id=s.run_id,cycle=0,specimen_id="a",stage="spc",operation="print",attempt=1,digest="g")
    b=dict(station="left",resource="printer:foo",printer_profile_id="P",revision=1)
    assert cell.reserve(a,b)["dispatch"]
    cell.record(a,dict(task_id="41"))
    release.finish(c,abandoned=True)
    assert cell.active("printer:foo")["status"] == "active"
    assert cell.occupied()
    cell.reconcile(a,dict(task_id="41",resource="printer:foo",terminal=True))
    await release.reconcile(c)
    assert not cell.occupied()
    assert not cell.reserve(dict(a,attempt=2),b)["dispatch"]
    assert cell.reserve(dict(a,run_id="next"),b)["dispatch"]
    await release.reconcile(c)
    assert cell.active("printer:foo")["status"] == "intent"


@pytest.mark.parametrize("route", ["equipment", "vision"])
def test_retry_failure_after_wait(unit, route):
    c, s, cell = terminal(unit)
    s.is_paused = True
    wait = s.run_metadata["guardian_recovery_wait"] = dict(run_id=s.run_id, status="waiting")
    if route == "vision":
        s.run_metadata["vision_ros_retry"] = dict(run_id=s.run_id, loop_id=0,
                                                  status="needs_attention", error="exhausted")
    else:
        s.run_metadata["equipment_entry_recovery"] = dict(loop_id=0, status="running", recovery_id="r")
    release.finish(c, failed=True)
    assert cell.occupied() and not cell.closures()
    wait["status"] = "retry_prepared"
    release.finish(c, failed=route == "equipment")
    assert not cell.occupied()


@pytest.mark.asyncio
async def test_printer_observer_rechecks_only_its_job(unit):
    c, s, cell = terminal(unit)
    a = dict(run_id=s.run_id, cycle=0, specimen_id="a", stage="spc", operation="print", attempt=1, digest="g")
    b = dict(station="left", resource="printer:foo", printer_profile_id="P", revision=1)
    assert cell.reserve(a, b)["dispatch"]
    cell.record(a, dict(task_id="41"))
    release.finish(c, abandoned=True)
    query = dict(ok=True, mqtt_snapshot=dict(ok=True, state_age_sec=0.1), selected_printer=dict(profile_id="P"))
    def prepare(options):
        assert options["health_only"] and options["status_only"] and options["force_mqtt_refresh"]
        return query
    profile = NS(profile_id="P", station="left")
    c._bound_printer = lambda target: NS(fleet_selection=lambda: (profile, None), prepare=prepare)
    for job, status in [("42", "FINISH"), ("41", "RUNNING"), ("41", "FINISH")]:
        query.update(observed_job_id=job, observed_job_state=status)
        await release.reconcile(c)
        released = job == "41" and status == "FINISH"
        assert bool(cell.occupied()) != released
        assert bool(cell.active("printer:foo")) != released


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["completed", "halted", "blocked", "waiting", "retry_prepared", "resume_entry"])
async def test_graph_stop_after_guardian_accounting(unit, monkeypatch, kind):
    c, s, cell = terminal(unit)
    monkeypatch.setattr(saved_runs, "capture", lambda ctrl: None)
    s.stage = Stage.COMPLETE
    s.loop_count = 1
    m = s.run_metadata
    if kind != "completed":
        m["planning_tail_halted"] = True
    if kind not in ("completed", "blocked"):
        status = kind if kind in ("waiting", "retry_prepared") else "stopped"
        m["guardian_recovery_wait"] = dict(run_id=s.run_id, loop_id=0, specimen_id="a", status=status)
    if kind == "resume_entry":
        m["_planning_resume_context"] = dict(cycle_index=1, current_spec=dict(specimen_id="a"))
        m["equipment_agent_payload"] = dict(failure_code="EQUIPMENT_WORKFLOW_REVIEW_REQUIRED",
                                            equipment_workflow_execution_id="workflow")

    async def done():
        return dict(ok=kind != "blocked", decision="stop", planned_final_stop=kind == "completed")

    task = asyncio.create_task(done())
    PlanningHandoff._set_planning_handoff_task(c, task)
    await task
    await asyncio.sleep(0)
    assert bool(cell.occupied()) == (kind not in ("halted", "blocked"))


@pytest.mark.asyncio
async def test_discard_only_after_reset_accepted(unit):
    from app.control.safety import ControllerSafety
    c, s, cell = terminal(unit)
    s.is_paused = True
    c._authorize_emergency_recovery = lambda **kwargs: {"ok": False}
    assert not (await ControllerSafety.emergency_reset(c))["ok"]
    assert cell.occupied() and not cell.closures()

    async def cancelled(*args, **kwargs):
        assert cell.occupied() and not cell.closures()

    async def event(*args, **kwargs):
        assert c._state is not s and not cell.occupied()

    c._authorize_emergency_recovery = lambda **kwargs: None
    c._cancel_active_runtime_task = cancelled
    c._cancel_operator_teleop_handoffs = lambda **kwargs: None
    c._reset_planning_transcript = lambda: None
    c._new_logger_bundle = lambda: NS(run_dir=c._deps.run_root/"new")
    c._deps.system_config = {}
    c._new_state = lambda mode: OrchestratorState(run_id="new", experiment_id="next", mode=mode)
    c._emit_control_event = event
    assert (await ControllerSafety.emergency_reset(c))["ok"]
    assert not cell.occupied() and s.run_id in cell.closures()


@pytest.mark.asyncio
async def test_equipment_waits_for_correlated_completion(unit, monkeypatch):
    from utils.equipment_runtime_service import EquipmentRuntimeService
    c, s, cell = terminal(unit)
    s.stage = Stage.EQUIPMENT
    ticket = cell.begin(s, "equipment")
    cell.finish(ticket, "unknown", session="workflow")
    release.finish(c, abandoned=True)
    root = cell.path.parent/"equipment_runtime"
    (root/"workflow_decisions"/"executions").mkdir(parents=True)
    (root/"executions").mkdir()
    workflow = dict(identity=dict(specimen_id="a"), execution_id="workflow", lifecycle="COMPLETED")
    physical = dict(identity=dict(specimen_id="a"), execution_id="measure-id", mode="live", lifecycle="RUNNING")

    def latest(service, *, run_id):
        assert run_id == s.run_id
        return physical if service.root == root else workflow

    monkeypatch.setattr(EquipmentRuntimeService, "latest", latest)
    await release.reconcile(c)
    assert cell.occupied()
    physical["lifecycle"] = "ABORTED"
    workflow["execution_id"] = "wrong"
    await release.reconcile(c)
    assert cell.occupied()
    workflow["execution_id"] = "workflow"
    await release.reconcile(c)
    assert not cell.occupied() and not cell.closures(pending=True)
