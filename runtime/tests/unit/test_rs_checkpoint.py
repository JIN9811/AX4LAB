"""No hardware is reached by a Saved runs restore or the mocked continuation."""
import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from agents.equipment.qm100t_cycle import planned_trial
from app import main, resume_routing, rs_checkpoint as ck, rs_startup, saved_runs as sr, workcell_review as wc
from app.control.design import DesignHandoff
from experiments import removal
from experiments.device_selection import RS
from experiments.resource_claims import ClaimStore
from orchestrator.approval_binding import graph_config_digest
from orchestrator.state import Mode, OrchestratorState, Stage

pytestmark = pytest.mark.usefixtures("handoff_no_external")


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / "runs"
    run, folder = root / "example", root / "discussion"
    folder.mkdir(parents=True)
    paths = NS(memory_root=tmp_path / "memory")
    with ClaimStore(paths.memory_root).transaction() as db:
        db.execute("INSERT INTO claims (action) VALUES ('opaque-legacy-id')")
    state = OrchestratorState(run_id=run.name, experiment_id="session", stage=Stage.SPECIMEN, mode=Mode.LIVE)
    graph = NS(id="graph", model_dump=lambda **kwargs: {"id":"graph"})
    task = dict(task_id="pickup", revision=4, target="physical", mode="planning")
    route = dict(printer="printer-id", station="printer_left", task=task, camera="wrist")
    clear = dict(task_id=removal.AUTO_TASK, revision=1, target="physical", mode="planning")
    spec = dict(specimen_id="cube", specimen_size_mm=[50]*3, existing_specimen=True, mtc_task=task,
                equipment_profile_id="utm", experiment_devices=dict(robot=RS, utm="utm"),
                fabrication_route=route, printer_selection=dict(policy="test"), printer_profile_id="printer-id",
                cas_scale=dict(profile_id="scale", revision=1, session_id="previous"),
                removal=clear, removal_review="expired", workcell_transfer_review=dict(task=task),
                equipment_agentic_confirm_execute=True)
    trial = dict(profile_id="utm", flow_digest="a"*64, confirmed=True,
                 parameters=dict(x_mm=50, y_mm=50, z_mm=50, speed_mm_min=50,
                                 end_displacement_mm=35, load_range_kgf=2000))
    spec["qm100t_trial"] = planned_trial(state, spec, trial)
    state.current_experiment_spec = spec
    manifest = "runtime/loops/loop-000001/design_agent/attempt-000001/manifest.json"
    (run / manifest).parent.mkdir(parents=True)
    (run / manifest).write_text(json.dumps(dict(run_id=run.name, experiment_id=state.experiment_id,
            execution_id="execution", loop_index=0, agent="design_agent", status="completed",pending_tools=0)))
    step = dict(run_id=run.name, mode="live", id="receipt", execution_id="execution",
                specimen_id="cube", loop_id=0, stage="design", operation="design",
                graph_hash="graph_hash", manifest=manifest, status="completed")
    (run / "workcell.jsonl").write_text(json.dumps(step)+"\n")
    (run / "runtime/live-progress.json").write_text(json.dumps(dict(schema="live_progress.v1",
        stage="specimen", phase="transition", run_id=run.name, step=step)))
    source = run / "planning/cube/experiment_spec.json"
    source.parent.mkdir(parents=True)
    source.write_text(json.dumps(spec))
    transcript = folder / "live_planning_transcript.jsonl"
    transcript.write_text(json.dumps(dict(role="design_ai", ok=True, experiment_spec={"specimen_id":"cube"}))
                          +"\n"+json.dumps(dict(role="manipulation_ai", ok=False))+"\n")
    from orchestrator.experimental_setup import SetupStore
    SetupStore(folder, folder.name)
    boundary = dict(status="consumed", experiment_id=state.experiment_id, task_id="plan",
                    design_started=True, workcell_review_required=True, key=f"{run.name}:planning-design:plan",
                    constraints={"existing_specimen":True})
    state.run_metadata.update(orchestrator_planning_boundary=boundary, workcell=step,
        rs_preparation=dict(phase="blocked", task=task, run_id=run.name),
        planning_cycle_contract=dict(total_cycles=1), experimental_setup_source=dict(session_id=folder.name),
        runtime_graph=dict(graph_hash="graph_hash",graph_id=graph.id), runtime_approvals={
            "cam":dict(status="approved",stage="design",binding=dict(graph_digest=graph_config_digest(graph)))})
    plan = dict(planning_session_id=folder.name, transcript_path=str(transcript),
                state=dict(run_id=run.name,stage="specimen"), is_running=False, is_planning_busy=False)
    c = DesignHandoff()
    c._state = state
    c._deps = NS(run_root=root, agent_context=NS(paths=paths), logging_config={})
    c._paths = paths
    c._active_graph_config = lambda:graph
    c._planning_request_lock = asyncio.Lock()
    c._error_resume_lock = asyncio.Lock()
    c._run_task = None
    c._admitting_execution = False
    c._active_safety_sources = lambda:[]
    c._planning_handoff_active = lambda:False
    c.planning_snapshot = lambda:plan
    c._rs_startup_permit = c._rs_service_review = c._workcell_camera = "stale"
    c._pending_rs_fabrication = "stale"
    return c, run, source


def save(sample):
    c, run, _ = sample
    ck.save(c._state, c.planning_snapshot(), run.parent, c._paths.memory_root)
    return sr.selection(run.parent, run.name)


def test_later_checkpoint_replaces_consumed_preparation(sample):
    c, run, _ = sample
    c._state.is_paused = True
    sr.capture(c)
    path = sr.selection(run.parent, run.name)
    assert path.stem == "rs_preparation" and c._state.run_metadata[ck.MARKER] == ck.digest(path)
    ck.claim(c, c._state)
    with pytest.raises(ValueError):
        sr.selection(run.parent, run.name)
    later = path.with_name("checkpoint.json")
    later.write_text("{}")
    later.chmod(0o600)
    assert sr.selection(run.parent, run.name) == later


@pytest.mark.parametrize("change", ["printer", "claim", "closed", "spec", "graph", "transcript"])
def test_stale_saved_design_rejected(sample, change):
    c, run, source = sample
    path = save(sample)
    if change == "printer":
        (run/"runtime/loops/loop-000001/specimen_agent").mkdir()
    if change == "claim":
        with ClaimStore(c._paths.memory_root).transaction() as db:
            db.execute("INSERT INTO claims (action) VALUES (?)",(json.dumps([run.name,0,"cube"]),))
    if change == "closed":
        with ClaimStore(c._paths.memory_root).transaction() as db:
            db.execute("CREATE TABLE cell_run_ends(run_id TEXT)")
            db.execute("INSERT INTO cell_run_ends VALUES (?)",(run.name,))
    if change == "spec":
        source.write_text("{}")
    if change == "graph":
        c._active_graph_config().model_dump = lambda **kw:{"id":"changed"}
    if change == "transcript":
        (run.parent / "discussion/live_planning_transcript.jsonl").write_text("changed")
    with pytest.raises(ValueError):
        ck.load(c,path)


@pytest.mark.asyncio
async def test_restore_new_review_and_same_run_resume_once(sample, monkeypatch):
    c, run, _ = sample
    path = save(sample)
    original = c._state.current_experiment_spec
    c._state = OrchestratorState(run_id="idle", experiment_id="different", stage=Stage.IDLE)
    detail = await sr.inspect_run(c, run.name)
    assert detail["can_restore"] and detail["kind"] == ck.KIND
    result = await sr.restore(c, run.name, detail["version"])
    assert result["actuation_performed"] is False and c._state.stage == Stage.SPECIMEN and c._state.is_paused
    assert not c._rs_startup_permit and not c._rs_service_review and not c._pending_rs_fabrication and not c._workcell_camera
    spec = c._state.current_experiment_spec
    assert not removal.authorized(c._state) and not spec["qm100t_trial"].get("confirmed")
    assert not spec.get("workcell_transfer_review") and not spec.get("equipment_agentic_confirm_execute")
    assert not c._state.run_metadata.get("runtime_approvals")
    assert not (await resume_routing.dispatch(c))["ok"]
    profile = NS(verified=True)
    manager = NS(config=NS(profiles={"printer-id":profile}), for_profile=lambda _:None)
    monkeypatch.setattr(main, "_printer_bridge_manager",lambda:manager)
    monkeypatch.setattr("device_bridges.printer_fleet.dispatch.manual_clearance",lambda _:None)
    monkeypatch.setattr(wc, "existing_printer_target",lambda _: "printer-id")
    monkeypatch.setattr(wc.planning_printer,"defaults",lambda *_:dict(printer_selection=spec["printer_selection"]))
    monkeypatch.setattr(main.app.state.experiment_devices,"snapshot",
                        lambda:dict(revision="devices", roles={"robot":dict(policy_matches=True)}))
    monkeypatch.setattr(wc,"selection",lambda _:spec["experiment_devices"])
    monkeypatch.setattr(wc,"requirements",lambda _:(True,True))
    scale = dict(spec["cas_scale"],session_id="reconnected")
    monkeypatch.setattr(wc,"scale_binding",lambda _:scale)
    async def inspect(owner,view,*args):
        view.update(routes=[spec["fabrication_route"]],utm="utm",removal=spec["removal"],
                    removal_identity=dict(spec["removal"],task_sha256="a"*64,xml_sha256="b"*64),
                    cas_scale=scale,flow_digest=spec["qm100t_trial"]["flow_digest"],preparation_required=False)
    monkeypatch.setattr(wc,"_inspect",inspect)
    preview = await wc.recovery(c)
    assert preview["scale_reconnected"] and not c._pending_rs_fabrication
    cmd = wc.RecoveryConfirmation(revision=preview["revision"],confirmed=True,prepare_rs=True,
                                   transfer_fit_confirmed=True,empty_pan_confirmed=True,removal_confirmed=True)
    with pytest.raises(ValueError):
        await wc.recovery(c,cmd.model_copy(update={"empty_pan_confirmed":False}))
    assert not c._pending_rs_fabrication
    assert (await wc.recovery(c,cmd))["status"] == "ready"
    assert removal.authorized(c._state) and c._state.current_experiment_spec["qm100t_trial"] == original["qm100t_trial"]
    tasks = []
    c._set_planning_handoff_task = tasks.append
    c._planning_handoff_active = lambda:bool(tasks and not tasks[-1].done())
    c._plc_service_start_rejection = AsyncMock(return_value=None)
    c._is_planning_test_spec = lambda _:False
    c._execution_context_for_owner = lambda *_:None
    c._schedule_post_run_vllm_transition = Mock()
    c._append_planning_message = AsyncMock()
    c._store_planning_resume_context = Mock()
    c._run_planning_design_stage = AsyncMock()
    c._run_planning_specimen_stage = AsyncMock(return_value={"pending":False})
    c._run_planning_cycle_series = AsyncMock(return_value={"ok":True})
    ready = AsyncMock()
    monkeypatch.setattr(rs_startup,"ensure_ready",ready)
    monkeypatch.setattr(rs_startup,"verify_pickup_tasks",AsyncMock())
    assert (await resume_routing.dispatch(c))["resume_stage"] == "rs_preparation"
    assert (await resume_routing.dispatch(c))["status"] == "already_running"
    assert (await tasks[0])["ok"]
    ready.assert_awaited_once()
    assert ready.await_args.kwargs["approved"]
    c._run_planning_design_stage.assert_not_awaited()
    c._run_planning_specimen_stage.assert_awaited_once()
    assert path.with_suffix(".claim").exists()
    with pytest.raises(ValueError):
        sr.selection(run.parent,run.name)


async def retry_blocked(sample, monkeypatch, *, count=1):
    """Use the real restored owner, retry path and JSONL writer, with no service startup."""
    from app.control.setup import PlanningSetup
    from app.control.transcript import PlanningTranscript
    from app.planning_display import PlanningDisplay

    class OfflineOwner(DesignHandoff, PlanningSetup, PlanningDisplay, PlanningTranscript):
        pass

    c, run, _ = sample
    path = save(sample)
    c.__class__ = OfflineOwner
    c._state = OrchestratorState(run_id="other", experiment_id="other", stage=Stage.IDLE)
    version = ck.digest(path)
    await sr.restore(c, run.name, version)
    c._broadcast_event = AsyncMock()
    c._planning_state_context = lambda: {}
    c._schedule_post_run_vllm_transition = Mock()
    c._run_planning_design_stage = AsyncMock()
    c._run_planning_specimen_stage = AsyncMock()
    state = c._state
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    c._run_workcell = (boundary["key"], {"existing_specimen": True})
    async def reject(*args, **kwargs):
        raise rs_startup.PreparationError("MAN service readiness failed. RS status unavailable.")
    monkeypatch.setattr(rs_startup, "before_fabrication", reject)
    for _ in range(count):
        state.is_paused = False
        result = await c._run_admitted_series(boundary, 1, None, rs_retry=NS(constraints=boundary["constraints"]))
        assert result["failure_code"] == "RS_PREPARATION_BLOCKED" and state.is_paused
        assert not path.with_suffix(".claim").exists()
    c._run_planning_design_stage.assert_not_awaited()
    c._run_planning_specimen_stage.assert_not_awaited()
    assert version == ck.digest(path)
    return c, path, c._planning_transcript_path()


@pytest.mark.asyncio
async def test_restorable_after_repeated_man_rejection(sample, monkeypatch):
    c, path, transcript = await retry_blocked(sample, monkeypatch, count=2)
    assert len(transcript.read_bytes().splitlines()) == 4
    c._state = OrchestratorState(run_id="fresh", experiment_id="other", stage=Stage.IDLE)
    result = await sr.restore(c, path.parent.parent.name, ck.digest(path))
    assert result["status"] == "workcell_review_required" and not result["actuation_performed"]
    assert c._state.is_paused and c._planning_message_total == 4
    assert not c._pending_rs_fabrication and not c._rs_service_review


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["original", "last", "operator", "copied", "extra", "corrupt"])
async def test_restored_retry_only_accepts_attested_failure(sample, monkeypatch, change):
    c, path, transcript = await retry_blocked(sample, monkeypatch, count=2)
    lines = transcript.read_bytes().splitlines(keepends=True)
    if change == "original":
        lines[0] = b" " + lines[0]
    elif change == "last":
        lines[-1] = lines[-1].replace(b"unavailable", b"restored")
    elif change == "operator":
        lines.append(b'{"role":"operator","content":"continue"}\n')
    elif change == "copied":
        lines.append(lines[-1])
    elif change == "extra":
        lines[-1] = (json.dumps(dict(json.loads(lines[-1]), confirmed=True))+"\n").encode()
    elif change == "corrupt":
        lines[-1] = lines[-1][:-2]
    transcript.write_bytes(b"".join(lines))
    with pytest.raises(ValueError):
        ck.load(c, path)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["missing", "version", "alias", "truncate", "reorder", "unrelated"])
async def test_retry_receipts_are_per_checkpoint_and_per_line(sample, monkeypatch, change):
    c, path, transcript = await retry_blocked(sample, monkeypatch, count=2)
    receipt, _ = sorted(path.parent.glob("rs_preparation-*.retry"))
    lines = transcript.read_bytes().splitlines(keepends=True)
    if change == "missing":
        receipt.unlink()
    elif change == "version":
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_bytes()), version="0"*64)))
    elif change == "alias":
        receipt.rename(path.parent/"copy")
        receipt.symlink_to(path.parent/"copy")
    elif change == "truncate":
        transcript.write_bytes(b"".join(lines[:-1]))
    elif change == "reorder":
        transcript.write_bytes(b"".join([*lines[:2], lines[-1], lines[-2]]))
    elif change == "unrelated":
        c._record_planning_message(dict(role="manipulation_ai", ok=False, content="unrelated"))
    with pytest.raises(ValueError):
        ck.load(c, path)


@pytest.mark.asyncio
async def test_man_rejection_before_event_broadcast_error_keeps_design(sample, monkeypatch):
    c, path, transcript = await retry_blocked(sample, monkeypatch)
    state = c._state
    c._broadcast_event = AsyncMock(side_effect=RuntimeError("broadcast failed"))
    state.is_paused = False
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    with pytest.raises(RuntimeError, match="broadcast failed"):
        await c._run_admitted_series(boundary, 1, None, rs_retry=NS(constraints=boundary["constraints"]))
    assert len(transcript.read_bytes().splitlines()) == 4
    restored, _ = ck.load(c, path)
    assert restored.is_paused and restored.current_experiment_spec["specimen_id"] == "cube"
    assert not path.with_suffix(".claim").exists()


@pytest.mark.asyncio
async def test_in_memory_only_failure_preserves_previous_disk_checkpoint(sample, monkeypatch):
    c, path, transcript = await retry_blocked(sample, monkeypatch)
    on_disk = transcript.read_bytes()
    receipts = list(path.parent.glob("rs_preparation-*.retry"))
    original = type(transcript).open

    def read_only(self, mode="r", *args, **kwargs):
        if self == transcript and mode == "a":
            raise PermissionError("read only")
        return original(self, mode, *args, **kwargs)

    monkeypatch.setattr(type(transcript), "open", read_only)
    state = c._state
    state.is_paused = False
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    result = await c._run_admitted_series(boundary, 1, None, rs_retry=NS(constraints=boundary["constraints"]))
    assert result["failure_code"] == "RS_PREPARATION_BLOCKED"
    assert transcript.read_bytes() == on_disk and list(path.parent.glob("rs_preparation-*.retry")) == receipts
    restored, _ = ck.load(c, path)
    assert restored.is_paused
