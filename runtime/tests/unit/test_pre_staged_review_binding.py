"""Live review to typed pickup, using only in-memory owners and a fixture printer."""
import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from agents.manipulation import saved_task
from agents.vision import pickup
from app import workcell_review as wc
from device_bridges.printer_fleet import dispatch
from experiments import device_selection, removal
from orchestrator.state import OrchestratorState, Stage
from tests.integration.supplied_instrument import reviewed_flow
from tests.integration.test_supplied_workcell import FixtureCell, admitted, position, request_pickup
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401
from utils.equipment_profiles import LEGACY_QM_PROFILE_ID as QM

pytestmark = pytest.mark.usefixtures("handoff_no_external")


async def reviewed(fleet, monkeypatch, side="left"):
    """Use the real session, setup receipt, workcell review and planning-spec builders."""
    from app import main

    profile = fleet.config.default_profile
    profile.station = f"printer_{side}"
    state = admitted(fleet)
    owner = FixtureCell(state, fleet)
    state.stage = Stage.IDLE
    state.current_experiment_spec = {}
    owner._paths = NS(memory_root=fleet.memory_root)
    owner._planning_session_id = "fixture"
    owner._setup_store = lambda: NS(snapshot=lambda: state.run_metadata["experimental_setup_snapshot"])
    owner._active_graph_config = lambda: NS(stage_dispatch=["manipulation", "equipment"])
    owner._validated_printer_defaults = lambda **kw: dict(printer_selection=dispatch.snapshot(fleet))
    values = dict(existing_specimen=True, specimen_size_mm=[50]*3, printer_profile_id="bench")
    pending = dict(purpose="run_review", pending_id="plan", request=dict(
        agreed_inputs=values, review=dict(identity={"run_id": state.run_id})))
    owner._planning_pending_request = lambda: pending

    devices = dict(robot=device_selection.RS, utm=QM)
    monkeypatch.setattr(device_selection, "selection", lambda root: devices)
    monkeypatch.setattr(wc, "selection", device_selection.selection)
    monkeypatch.setattr(wc.workcell_camera, "choice", lambda owner: None)
    monkeypatch.setattr(wc, "scale_binding", lambda owner: dict(profile_id="cas", session_id="session", revision=2))
    monkeypatch.setattr("app.device_selection.ensure_idle", lambda owner: None)
    monkeypatch.setattr(main, "_printer_bridge_manager", lambda: fleet)
    monkeypatch.setattr(main, "_equipment_skill_flow_store",
                        lambda: NS(get=lambda key: dict(reviewed_flow(), profile_id=QM)))
    printer = dict(profile_id="bench", camera_key="wrist", station=profile.station, verified=True, enabled=True)
    roles = dict(robot=dict(selected=devices["robot"]), utm=dict(selected=QM, options=[]),
                 printer=dict(policy="fixed", selected="bench", allowed=["bench"], options=[printer]))
    service = main.app.state.experiment_devices
    monkeypatch.setattr(service, "current", lambda: owner)
    monkeypatch.setattr(service, "snapshot", lambda: dict(revision="devices", roles=roles))
    inventory = [dict(id=f"printer-scale-utm-{side}", revision=3), dict(id=removal.AUTO_TASK, revision=4)]
    monkeypatch.setattr(wc.device_capabilities, "_inventory", AsyncMock(return_value=("live_index", inventory)))
    monkeypatch.setattr("device_bridges.lerobot.saved_runs.removal_identity", AsyncMock(return_value={
        "task_id": removal.AUTO_TASK, "revision": 4, "task_sha256": "b"*64, "xml_sha256": "c"*64}))

    view = await wc.preview(owner, "plan")
    assert view["pickup_sequence"] == "staged_before_start" and not view["issues"]
    command = wc.Confirmation(pending_id="plan", revision=view["revision"], confirmed=True,
                              transfer_fit_confirmed=True, empty_pan_confirmed=True, removal_confirmed=True,
                              parameters=wc.Parameters(speed_mm_min=50., end_displacement_mm=35., load_range_kgf=2000))
    assert (await wc.confirm(owner, command))["reviewed"]
    inputs = await wc.for_execution(owner, pending, values)
    boundary = state.run_metadata["orchestrator_planning_boundary"] = dict(key="run:planning-design:1")
    wc.bind_run(owner, boundary, inputs)
    assert wc.run_inputs(owner)["pickup_sequence"] == "staged_before_start"
    base = dict(specimen_id="sample", candidate_id="reference", geometry_role="reference_only",
                existing_specimen=True, specimen_size_mm=[50]*3)
    state.current_experiment_spec = owner._planning_design_spec(base, values, 1)
    assert removal.authorized(state)
    assert not fleet.mqtt_client.command
    state.stage = Stage.SPECIMEN
    return owner


@pytest.mark.parametrize("side", ["left", "right"])
async def test_review_to_lower_bed_and_saved_observation_without_manual_wait(fleet, monkeypatch, side):
    owner = await reviewed(fleet, monkeypatch, side)
    state = owner._state
    cell = await position(fleet, state)
    request = await request_pickup(cell, monkeypatch)
    signal = request["observation"]["vision_signal"]
    assert signal["station"] == f"printer_{side}"
    assert signal["task_id"] == request["mtc_task"]["task_id"] == f"printer-scale-utm-{side}"
    assert request["confirm_live_execute"] and not request["dry_run"]
    assert pickup.matches(state, request)
    restored = OrchestratorState.model_validate_json(state.model_dump_json())
    assert not saved_task.blockers(restored, request)
    stale = deepcopy(request)
    restored.latest_observations["vision_signal"]["expires_at"] = "2021-01-01T00:00:00+00:00"
    stale["observation"]["vision_signal"] = restored.latest_observations["vision_signal"]
    assert saved_task.blockers(restored, stale) == ["reviewed_pickup_observation_required"]
    state.run_metadata["orchestrator_planning_boundary"]["key"] = "different"
    with pytest.raises(ValueError, match="workcell review expired"):
        wc.run_inputs(owner)


@pytest.mark.parametrize("interrupted", ["waiting", "old_resolved", "legacy"])
async def test_restoring_a_manual_pause_never_upgrades_a_transfer(fleet, monkeypatch, interrupted):
    owner = await reviewed(fleet, monkeypatch)
    state = owner._state
    await position(fleet, state)
    if interrupted == "legacy":
        state.current_experiment_spec["workcell_transfer_review"].pop("pickup_sequence")
    record = pickup._placement_request(pickup._scope(state)).data["vision_operator_intervention"]
    if interrupted == "old_resolved":
        record.update(status="resolved", hands_clear=True, specimen_placed=True, resolved_at="2021-01-01T00:00:00+00:00")
    state.run_metadata["vision_operator_intervention"] = record
    restored = OrchestratorState.model_validate_json(state.model_dump_json())
    tool = AsyncMock(return_value={"status": "accepted"})
    monkeypatch.setattr(pickup, "select_vision_tool", tool)
    result = await pickup.delegate(restored, NS(tools=NS(has_saved_transfer=lambda: True)), 180_000)
    assert not result.success
    assert restored.run_metadata["vision_operator_intervention"] == record
    tool.assert_not_awaited()


def save_observation_failure(owner, request, root):
    """Write isolated first-attempt evidence in the formats produced by the owners."""
    from agents.core.orchestrator.error_recovery import capability, evidence
    from agents.manipulation.decision import claim_skill_execution
    from app import scene_recovery as scene
    from utils.utm_clear_cycle import scope

    state = owner._state
    m, spec = state.run_metadata, state.current_experiment_spec
    task, robot, error = request["mtc_task"], "e"*32, "Printer pickup unavailable"
    assert claim_skill_execution(state, task["task_id"], request)
    state.stage, state.is_paused = Stage.GUARDIAN, True
    owner._bind_planning_cycle_contract(spec)
    m["_planning_resume_context"] = dict(kind="planning_cycle_series", phase="tail", current_spec=deepcopy(spec),
                                        cycle_index=1, total_cycles=1, design_constraints={})
    m["rs_preparation"] = dict(run_id=state.run_id, phase="ready", removal_review=dict(
        scope(state), experiment_id=state.experiment_id, task=spec["removal"], identity=wc.run_inputs(owner)["removal_identity"]))
    m["transfer_tare"] = []
    m["vision_signal"] = deepcopy(request["observation"]["vision_signal"])
    receipt = dict(task, id=robot, robot_run_id=robot, status="FAILED", message=error, error=error,
                   execution_target="physical", plan_only=False, node_states={}, xml_sha256="f"*64,
                   research=dict(request["research"], target="physical"), observation_return_proof="a"*64)
    m["mtc_execution"] = dict(status="FAILED", receipt=receipt, robot_run_id=robot,
                              **{k: request[k] for k in ("research", "mtc_task", "runtime_mode", "dry_run", "confirm_live_execute")})
    result = m["manipulation_result"] = dict(receipt, ok=False, failure_code="MTC_EXECUTION_INCOMPLETE",
        research=request["research"], mtc_task=task, observation=deepcopy(request["observation"]), session_id=request["session_id"])
    failed = dict(scope(state), stage="manipulation", experiment_id=state.experiment_id, agent="manipulation_agent",
                  created_at="2020", gate_id="old", decision="block", phase="post", reason_code="AGENT_RESULT_FAILED",
                  audit_log=dict(agent_attempt=dict(specimen_id=spec["specimen_id"], task_id=task["task_id"])),
                  alarms=[dict(reason_code="AGENT_RESULT_FAILED", severity="blocking", source_path="payload"),
                          dict(reason_code="MTC_EXECUTION_INCOMPLETE", severity="blocking",
                               source_path="payload.manipulation", message=error)])
    m["guardian_gates"] = [failed]
    m["guardian_recovery_wait"] = dict(scope(state), status="waiting", action="recover",
                                      graph_gate_pressure=scene.GuardianAgent._resolve_graph_gate_pressure(state))
    facts = evidence(state, failed)
    proposal = dict(status="reviewed", owner="orchestrator_agent", action="reobserve", tool="route_failure",
                    evidence=facts, call_id="pick-again", capability=capability(state, facts))
    run = root / state.run_id
    folder = run / "runtime/loops/loop-000001/manipulation_agent/attempt-000001"
    folder.mkdir(parents=True)
    (folder / "result.json").write_text(json.dumps(dict(status="failed", data=dict(manipulation=result))))
    entry = dict(scope(state), id="transfer", operation="transfer", resources=["utm_platen"],
                 manifest=str((folder / "manifest.json").relative_to(run)))
    (run / "workcell.jsonl").write_text("".join(json.dumps(dict(entry, status=s))+"\n" for s in ("running", "unknown")))
    (run / "guardian_events.jsonl").write_text(json.dumps(failed)+"\n")
    session = root / "fixture"
    session.mkdir()
    (session / "experimental_setup.json").write_text(json.dumps(dict(session_id="fixture")))
    transcript = session / "live_planning_transcript.jsonl"
    message = dict(role="system", content=error)
    transcript.write_text(json.dumps(message)+"\n")
    plan = dict(transcript_path=str(transcript), planning_session_id="fixture", state=dict(run_id=state.run_id),
                messages=[scene.PlanningDisplay._compact_planning_message_for_display(message)])
    snapshot = dict(state=state.model_dump(mode="json"), is_running=False, equipment_runtime=dict(execution=None))
    assert scene.save(snapshot, plan, root, state.run_id, review=proposal) == robot
    return robot


async def test_right_staged_recovery_binds_failed_observation_to_separate_review(fleet, monkeypatch, tmp_path):
    from app import scene_recovery as scene, transfer_recheck
    from app.routes.run_recovery import ReturnApproval

    owner = await reviewed(fleet, monkeypatch, "right")
    cell = await position(fleet, owner._state)
    first = await request_pickup(cell, monkeypatch)
    robot = save_observation_failure(owner, first, tmp_path)
    owner._state, row, _ = scene.load(tmp_path, owner._state.run_id, returned=True)
    state = owner._state
    m = state.run_metadata
    assert "vision_operator_intervention" not in m
    assert scene.staged_source(state) == first["observation"]["vision_signal"]
    assert not pickup.matches(state, first)
    scene.attach_review(state, row, returned=True)
    placement = m["return_review_wait"]["placement"]
    assert placement["status"] == "waiting_for_specimen"
    assert "vision_operator_intervention" not in m
    approval = ReturnApproval(placement_id=placement["placement_id"], robot_run_id=robot, specimen_placed=True,
                              empty_return_confirmed=True, hands_clear=True, empty_pan=True, clear_platen=True,
                              removal_confirmed=True)
    owner._deps = NS(run_root=tmp_path)
    owner.snapshot = lambda: dict(is_running=False)
    owner._planning_handoff_active = lambda: False
    owner._planning_request_lock = asyncio.Lock()
    owner._admitting_execution = False
    owner._emit_control_event = AsyncMock()
    tasks = []
    owner._set_planning_handoff_task = tasks.append
    renewed = []

    async def resume_at_vision(**kwargs):
        state.stage = kwargs["resume_tail_stage"]
        assert state.stage == Stage.VISION and not pickup.matches(state, first)
        result = await pickup.delegate(state, NS(tools=NS(has_saved_transfer=lambda: True)), 180_000)
        state.latest_observations = result.data["observation"]
        state.stage = Stage.MANIPULATION
        request = saved_task.payload_for(state, first["mtc_task"], m["specimen_result"], state.latest_observations)
        assert not saved_task.blockers(state, request)
        renewed.append(request)
        return {"decision": "test_boundary"}

    owner._run_planning_cycle_series = resume_at_vision
    check = AsyncMock()
    monkeypatch.setattr(scene, "review_console", check)

    m["vision_signal"]["print_job_id"] = "previous"
    with pytest.raises(ValueError):
        await scene.retry(owner, state.run_id, approval, returned=True)
    m["vision_signal"]["print_job_id"] = "park-1"
    m["vision_operator_intervention"] = deepcopy(placement)
    with pytest.raises(ValueError):
        await scene.retry(owner, state.run_id, approval, returned=True)
    del m["vision_operator_intervention"]
    check.assert_not_awaited()
    assert not tasks
    assert (await scene.retry(owner, state.run_id, approval, returned=True))["resume_stage"] == "vision"
    await tasks[0]
    check.assert_awaited_once()
    review = m["scene_retry"]
    assert not review.get("error"), review.get("error")
    signal = renewed[0]["observation"]["vision_signal"]
    assert signal["placement_id"] == approval.placement_id and "pickup_sequence" not in signal
    assert renewed[0]["session_id"] == first["session_id"] + "-" + approval.placement_id
    assert "prior_placement" not in review
    assert review["prior_pickup"] == first["observation"]["vision_signal"]
    assert m["vision_operator_intervention"]["placement_id"] == approval.placement_id
    review["prior_execution"] = m["mtc_execution"]
    run = tmp_path / state.run_id
    assert transfer_recheck._original(state, run, review)["gate_id"] == "old"
    path = run / "recovery/return_review.claim"
    claim = json.loads(path.read_text())
    claim["prior_pickup"]["station"] = review["prior_pickup"]["station"] = "printer_left"
    path.write_text(json.dumps(claim))
    with pytest.raises(ValueError, match="Original staged pickup changed"):
        transfer_recheck._original(state, run, review)
