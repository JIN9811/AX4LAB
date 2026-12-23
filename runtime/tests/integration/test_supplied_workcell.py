"""One supplied specimen across the actual owner contracts, with offline I/O only."""
import asyncio
import time
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agents.equipment import qm100t_cycle as qm
from tests.integration.supplied_instrument import Instrument, reviewed_flow
from utils.utm_specimen_presence import UTM_CLEAR_ROI_XYXY, UTM_CLEAR_CAMERA_TOPICS
from agents.manipulation import saved_task
from agents.specimen.agent import SpecimenMakingAgent
from agents.vision import pickup
from app.controller import MainController
from device_bridges.printer_fleet import bridge, dispatch
from experiments import removal, transfer_mass
from experiments.workcell import Workcell, Busy
from tests.unit.test_serial_service import profile, rig  # noqa: F401
from utils import utm_clear_cycle as clear
from experiments.device_selection import RS
from orchestrator.state import Mode, OrchestratorState, Stage
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401

pytestmark = pytest.mark.usefixtures("handoff_no_external")


def admitted(fleet):
    state = OrchestratorState(run_id="run", experiment_id="synthetic", mode=Mode.LIVE, stage=Stage.SPECIMEN)
    state.active_goal = "Maximize energy density up to 50% compressive strain."
    state.current_experiment_objective = {"metric_name": "energy_density_50pct_MJ_per_m3", "direction": "maximize"}
    size = [50, 50, 50]
    task = dict(task_id="printer-scale-utm-left", target="physical", mode="planning", revision=3)
    state.current_experiment_spec = spec = dict(
        specimen_id="sample", specimen_size_mm=size, existing_specimen=True, candidate_id="supplied",
        objective_type="maximize_energy_density_50pct",
        stl_path="/fixture/reference-only.stl", printer_profile_id="bench", printer_selection=dispatch.snapshot(fleet),
        lerobot_profile_id=RS, experiment_devices=dict(robot=RS), mtc_task=task, active_cam_camera_key="wrist",
        equipment_profile_id="press", cas_scale=dict(profile_id="cas", session_id="session", revision=2),
        fabrication_route=dict(printer="bench", station="printer_left", task=task, camera="wrist"),
        workcell_transfer_review=dict(task=task, size=size, run_id=state.run_id, specimen_id="sample"),
    )
    spec["qm100t_trial"] = qm.planned_trial(state, spec, dict(
        profile_id="press", flow_digest=qm.flow_digest(reviewed_flow()), confirmed=True,
        parameters=dict(x_mm=50., y_mm=50., z_mm=50., end_displacement_mm=35.,
                        speed_mm_min=50., load_range_kgf=2000)))
    removal.issue(state, dict(task_id=removal.AUTO_TASK, target="physical", mode="planning", revision=4))
    field = "settings.printer.autoejection"
    settings = {field: dict(owner="specimen", target="bench", session_id="fixture", values={"post_print_action": "lower_bed"})}
    receipt = dict(owner="specimen", run_id="run", request_id="finish:specimen:run", status="applied",
                   expected=deepcopy(settings), readback=deepcopy(settings))
    block = dict(topic_key=field, owners=["specimen"], confirmed_proposal_id="finish",
                 application_status="applied", agreement_status="confirmed", validation_status="valid",
                 confirmed_values=deepcopy(settings), effective_values=deepcopy(settings), receipts={"specimen": receipt})
    state.run_metadata.update(
        experimental_setup_source=dict(settings=settings, session_id="fixture", proposal_ids=["finish"]),
        experimental_setup_snapshot=dict(run_id="run", blocks=[block],
                                         admission=dict(status="admitted", proposal_ids=["finish"], blockers=[])))
    return state


class FixtureCell(MainController):
    def __init__(self, state, fleet):
        self._state = state
        self._run_starting = True
        self._test_scenario = SimpleNamespace(is_submitting=lambda: False, active=False)
        self._active_safety_sources = lambda: []
        self._bound_printer = lambda assignment: dispatch.bound_manager(fleet, assignment)
        self._vision_intervention_resume_event = asyncio.Event()
        self._plc_service_start_rejection = AsyncMock(return_value=None)
        self._append_planning_message = AsyncMock()
        self.emit_runtime_event = AsyncMock()


async def position(fleet, state):
    agent = SpecimenMakingAgent()
    prepared = await agent._prepare_fabrication_async(state, SimpleNamespace(tools=None))
    packet = prepared["printer_payload"]
    assert packet["existing_specimen"] and packet["prefer_http_artifact"]
    assert "stl_path" not in packet["experiment_spec"]
    with bridge.printer_run_scope(state, prepared["reviewed_printer"]):
        dispatch.admission(fleet, packet)
        response = dispatch.dispatch(fleet, packet)
    assert response["ok"], response.get("failure_code")
    assert response["print_result"]["post_print_action"] == "lower_bed"
    assert response["print_result"]["print_body_skipped"]
    result = agent._finalize_fabrication(state, prepared, dict(
        specimen_decision=dict(status="accepted", reason="Reviewed synthetic route."),
        experiment_response=dict(ok=True, bridge_result=response)))
    assert result.success, result.summary
    payload = state.run_metadata["specimen_result"] = result.data["specimen_result"]
    cell = FixtureCell(state, fleet)
    completion = await cell._await_specimen_printer_completion_before_vision(state.current_experiment_spec, payload)
    assert completion["task_id"] == "park-1"
    state.run_metadata["specimen_result"] = cell._apply_printer_completion_wait_to_specimen(payload, completion)
    state.stage = Stage.VISION
    return cell


async def request_pickup(cell, monkeypatch):
    state = cell._state
    ctx = SimpleNamespace(tools=SimpleNamespace(has_saved_transfer=lambda: True))
    review = AsyncMock(return_value={"status": "accepted"})
    monkeypatch.setattr(pickup, "select_vision_tool", review)
    staged = state.current_experiment_spec["workcell_transfer_review"].get("pickup_sequence")
    if not staged:
        # Restore a previously issued challenge. No new run should emit one.
        hold = pickup._placement_request(pickup._scope(state))
        assert hold.success and hold.data["pending_operator_input"], hold.summary
        review.assert_not_awaited()
        state.is_paused = True
        record = state.run_metadata["vision_operator_intervention"] = hold.data["vision_operator_intervention"]
        assert record["print_job_id"] == "park-1"
        blocked = await pickup.delegate(state, ctx, 180_000)
        assert not blocked.success
        review.assert_not_awaited()
        with pytest.raises(ValueError):
            await cell._confirm_existing_specimen("wrong-id")
        assert state.is_paused
        resolved = await cell._confirm_existing_specimen(record["placement_id"])
        assert resolved["ok"] and not state.is_paused and cell._vision_intervention_resume_event.is_set()
    result = await pickup.delegate(state, ctx, 180_000)
    assert result.success and result.next_hint == "manipulation"
    review.assert_awaited_once()
    observation = state.latest_observations = result.data["observation"]
    assert observation["vision_signal"]["physical_detection_claimed"] is False
    if staged:
        signal = observation["vision_signal"]
        assert signal["pickup_sequence"] == "staged_before_start"
        assert signal["evidence_kind"] == "acquisition_request" and not signal["capture_performed"]
        assert not {"placement_id", "hands_clear", "specimen_placed"}.intersection(signal)
        assert not state.is_paused and "vision_operator_intervention" not in state.run_metadata
        assert "pending_operator_input" not in result.data and "vision_operator_intervention" not in result.data
        cell._plc_service_start_rejection.assert_not_awaited()
    state.stage = Stage.MANIPULATION
    request = saved_task.payload_for(state, state.current_experiment_spec["mtc_task"],
                                     state.run_metadata["specimen_result"], observation)
    assert request["research"]["print_job_id"] == "park-1"
    assert saved_task.blockers(state, request) == []
    return request


async def test_supplied_job_binds_placement_and_next_transfer(fleet, monkeypatch):
    state = admitted(fleet)
    cell = await position(fleet, state)
    request = await request_pickup(cell, monkeypatch)
    stale = deepcopy(request)
    stale["research"]["print_job_id"] = "previous"
    assert saved_task.blockers(state, stale) == ["reviewed_pickup_observation_required"]


class OfflineTools:
    """Only in-memory serial responses and task receipts are available."""
    def __init__(self, rig, monkeypatch, *, fail_zero=False, late=False):
        from device_bridges.serial_communication import service
        self.scale, transport, _ = rig
        self.cas = profile(self.scale)
        self.scale.connect(self.cas["id"])
        self.calls = []
        self.readings = iter(([b"0.02"] if fail_zero else [b"0.00"])*3 + [b"30.77"]*3)
        self.late = late
        self.reply = None
        monkeypatch.setattr(service, "open_transport", self.scale.transport_factory)

        def write(data):
            self.calls.append(data)
            if data == b"P":
                transport[0].queue.put(b"14:55:57 W: " + next(self.readings) + b" g\r\n")
            return len(data)

        transport[0].write = write

    def resource(self, tool):
        if tool == "equipment.qm_input_readiness":
            return lambda params: dict(ok=True, blocked=False)
        if tool == "equipment.qm100t_measurement_reader":
            return self.instrument.reader
        assert tool == "serial.existing_owner"
        return lambda: self.scale

    def call(self, tool, payload):
        from datetime import datetime, timezone

        assert tool == "vision.utm_specimen_presence.capture"
        assert payload["material"] == "high_chroma_red"
        assert not payload["auto_start_runtime"]
        if "frame-wait" not in self.calls:
            self.calls.append("frame-wait")
            return dict(ok=False, failure_code="ROS_IMAGE_TIMEOUT")
        self.calls.append("verify")
        identity = {key: payload[key] for key in ("run_id", "loop_id", "specimen_id", "session_id")}
        return dict(**identity, ok=True, clear_confirmed=True, detected=False, status="clear", roi_valid=True,
                    inspection_method="fixed_platen_roi", roi_xyxy=list(UTM_CLEAR_ROI_XYXY),
                    topic=sorted(UTM_CLEAR_CAMERA_TOPICS)[0], camera_profile_id="camera_utm_primary",
                    frame_timestamp=time.time(), captured_at=datetime.now(timezone.utc).isoformat(),
                    evidence_path="clearance.png")

    async def _call_tool(self, ctx, tool, payload):
        from agents.manipulation.terminal_receipt import LOST
        from datetime import datetime, timezone
        assert ctx.tools is self
        assert payload["research"]["print_job_id"] == "park-1"
        if tool == "lerobot.manipulation.status":
            assert self.late and payload["robot_run_id"] == self.reply["robot_run_id"]
            self.calls.append("lookup")
            return deepcopy(self.reply)
        assert tool == "lerobot.manipulation.start"
        task = payload["mtc_task"]
        self.calls.append(task["task_id"])
        run = "receipt-" + task["task_id"]
        at = datetime.now(timezone.utc).isoformat()
        result = dict(**task, id=run, robot_run_id=run, status="SUCCEEDED", mode_tag="fixture", ok=True,
                      schema="controlled.task.v1", plan_only=False, execution_target="physical",
                      xml_sha256="b"*64, research={**payload["research"], "target": "physical"},
                      started_at=at, finished_at=at)
        if task["task_id"] == removal.AUTO_TASK:
            result["utm_removal"] = {"robot_run_id": run, "source": "saved_mtc"}
            return result
        assert self.calls == [b"Z", b"P", b"P", b"P", "printer-scale-utm-left"]
        reads = [await asyncio.to_thread(self.scale.read, self.cas["id"], .8) for _ in range(3)]
        sample = dict(weight_g=30.77, job_id="measure-1", node_id="place", measurement_state="measured",
                      measurement_at=time.time(), weight_sequences=[r["sequence"] for r in reads],
                      **{"scale_"+k: v for k,v in transfer_mass.binding(self.scale).items()})
        result.update(node_states={"observe": "SUCCESS", "pickup": "SUCCESS", "place": "SUCCESS"},
                      pickup_execution=dict(node_id="pickup", observation_node_id="observe", robot_run_id=run,
                                            station="printer_left", source="saved_mtc"),
                      utm_placement=dict(node_id="place", robot_run_id=run, source="mtc_terminal_utm_transfer"),
                      measurements={"measure-1": sample})
        self.reply = deepcopy(result)
        if self.late:
            return {**result, "status": "UNKNOWN", "error": LOST, "finished_at": None}
        return result


async def onboard(fleet, rig, monkeypatch, **kwargs):
    tools = OfflineTools(rig, monkeypatch, **kwargs)
    state = admitted(fleet)
    state.current_experiment_spec["workcell_transfer_review"]["pickup_sequence"] = "staged_before_start"
    state.current_experiment_spec["cas_scale"] = transfer_mass.binding(tools.scale)
    cell = await position(fleet, state)
    payload = await request_pickup(cell, monkeypatch)
    ctx = SimpleNamespace(tools=tools, paths=SimpleNamespace(memory_root=fleet.memory_root))
    return state, ctx, payload


async def test_nonzero_empty_scale_cannot_start_transfer(fleet, rig, monkeypatch):
    state, ctx, payload = await onboard(fleet, rig, monkeypatch, fail_zero=True)
    outcome = await saved_task.execute(ctx.tools, state, ctx, payload)
    assert outcome["failure_code"] == "CAS_TARE_REQUIRED"
    assert ctx.tools.calls == [b"Z", b"P", b"P", b"P"]
    assert "mtc_execution" not in state.run_metadata and "transfer_mass" not in state.run_metadata


async def deliver(fleet, rig, monkeypatch, late=False):
    state, ctx, payload = await onboard(fleet, rig, monkeypatch, late=late)
    cell = Workcell(fleet.memory_root)
    ticket = cell.begin(state, "manipulation")
    result = await saved_task.execute(ctx.tools, state, ctx, payload)
    assert result["ok"], result.get("failure_code")
    cell.finish(ticket, "completed", session=result["session_id"])
    state.run_metadata["manipulation_result"] = result
    mass = transfer_mass.require(state, fleet.memory_root)
    assert mass["identity"]["print_job_id"] == "park-1"
    assert mass["mass_g"] == 30.77 and not mass["estimated"]
    assert ctx.tools.calls == ([b"Z", b"P", b"P", b"P", "printer-scale-utm-left",
                                b"P", b"P", b"P"] + (["lookup"] if late else []))
    with pytest.raises(Busy):
        cell.begin(state, "manipulation")
    state.stage = Stage.VISION
    proof = saved_task.placement_context(state, payload["session_id"])
    assert proof["ready_for_utm_snapshot"]
    assert not saved_task.placement_context(state, "foreign-session")
    with pytest.raises(Busy, match="RS_PLACEMENT_EVIDENCE_REQUIRED"):
        cell.confirm_transfer(state)
    observation = dict(**clear.scope(state), detected=True, rollout_stopped=True, rollout_stop_status="STOPPED",
                       detector="high_chroma_red_hsv_largest_component", roi_xyxy=list(UTM_CLEAR_ROI_XYXY),
                       session_id=result["session_id"], evidence_path="placement.png", post_place_interlock=proof)
    clear.merge_utm_clear_cycle(state, Stage.VISION, dict(observation={"vision_manipulation_completion": observation}))
    cell.confirm_transfer(state)
    assert cell.occupied()
    return state, ctx, cell


@pytest.mark.parametrize("late", [False, True])
async def test_identity_across_zero_transfer_mass_and_placement(fleet, rig, monkeypatch, late):
    await deliver(fleet, rig, monkeypatch, late)


async def compress(state, ctx, cell, tmp_path, monkeypatch):
    state.stage = Stage.EQUIPMENT
    ticket = cell.begin(state, "equipment")
    trial = state.current_experiment_spec["qm100t_trial"]
    number = trial["test_no"]
    ctx.tools.instrument = agent = Instrument(tmp_path, number, monkeypatch)
    result = await agent._run_equipment_skill_flow(state, ctx, reviewed_flow())
    assert result.success, (result.summary, result.data.get("equipment_handoff"))
    assert agent.steps == list(qm.ORDER) and agent.collects == 1
    assert result.data["equipment_result"]["data_acquisition"]["test_no"] == number
    assert result.data["raw_data_export"]["sha256"] == result.data["utm_data_ready"]["sha256"]
    cell.finish(ticket, "completed", session=number)
    state.run_metadata.update(result.data)
    clear.merge_utm_clear_cycle(state, Stage.EQUIPMENT, result.data)
    assert clear.current_clear(state)["state"] == "requested"
    assert state.run_metadata["utm_clear_next_stage"] == "manipulation"
    assert cell.occupied()
    return agent


async def dispose(state, ctx, cell, monkeypatch, tmp_path):
    from agents.manipulation import decision as manipulation
    from agents.vision import decision as vision

    review = dict(status="accepted", scope_valid=True)
    selection = AsyncMock(return_value=review.copy())
    confirmation = AsyncMock(return_value=review.copy())
    visual_review = AsyncMock(return_value=review.copy())
    monkeypatch.setattr(manipulation, "select_manipulation_tool", selection)
    monkeypatch.setattr(manipulation, "review_manipulation_result", confirmation)
    monkeypatch.setattr(vision, "review_visual_evidence", visual_review)
    state.stage = Stage.MANIPULATION
    ticket = cell.begin(state, "manipulation")
    assert ticket["operation"] == "remove"
    spec = state.current_experiment_spec
    result = await clear.run_clear_manipulation(state, ctx, spec=spec, agent=ctx.tools)
    clear.merge_utm_clear_cycle(state, Stage.MANIPULATION, result.data)
    execution = clear.current_clear(state)
    assert execution["state"] == "waiting", execution.get("failure_code")
    selection.assert_awaited_once()
    assert selection.await_args.args[3]["target_location"] == "discard_bin"
    assert removal.verified(state, execution)
    cell.finish(ticket, "waiting", session=execution["session_id"])
    assert not cell.release_verified(state) and cell.occupied()
    state.stage = Stage.VISION
    for expected in ("waiting", "done"):
        frame = await clear.run_clear_vision(state, ctx, artifact_dir=tmp_path)
        clear.merge_utm_clear_cycle(state, Stage.VISION, frame.data)
        execution = clear.current_clear(state)
        assert execution["state"] == expected, execution.get("failure_code")
        if expected == "waiting":
            assert not cell.release_verified(state) and cell.occupied()
            assert state.run_metadata["utm_clear_next_stage"] == "vision"
            confirmation.assert_not_awaited()
            visual_review.assert_not_awaited()
    assert ctx.tools.calls[-3:] == [removal.AUTO_TASK, "frame-wait", "verify"]
    assert execution["success"] is True
    confirmation.assert_awaited_once()
    visual_review.assert_awaited_once()
    assert state.run_metadata["utm_clear_next_stage"] == "analysis"
    assert cell.release_verified(state) and not cell.occupied()
    assert not cell.release_verified(state)
    # Re-observing the same terminal result must never repeat disposal.
    terminal = await clear.run_clear_manipulation(state, ctx, spec=spec, agent=ctx.tools)
    assert terminal.success and ctx.tools.calls.count(removal.AUTO_TASK) == 1


async def test_supplied_trial_follows_reviewed_flow(fleet, rig, monkeypatch, tmp_path):
    state, ctx, cell = await deliver(fleet, rig, monkeypatch, late=True)
    agent = await compress(state, ctx, cell, tmp_path, monkeypatch)
    assert agent.path.read_bytes() == agent.csv
    assert agent.requests == ["/raw-data/settings", "/raw-data/collect", "/artifacts/qm-original"]
    await dispose(state, ctx, cell, monkeypatch, tmp_path)
    await analyze(state, ctx, tmp_path, agent)


async def analyze(state, ctx, tmp_path, instrument):
    from agents.analysis.agent import AnalysisAgent
    from tests.unit.test_analysis_agent import _CtxStub

    state.stage = Stage.ANALYSIS
    analysis_ctx = _CtxStub()
    analysis_ctx.paths = SimpleNamespace(memory_root=ctx.paths.memory_root, run_root=tmp_path / "runs")
    result = await AnalysisAgent().run(state, analysis_ctx)
    analysis = result.data["analysis"]
    assert result.success, (result.summary, analysis.get("failure_code"), analysis.get("equipment_handoff_gate"))
    assert analysis["specimen_geometry"]["mass_g"] == 30.77
    assert analysis["source"]["cas_mass"]["sha256"] == state.run_metadata["transfer_mass"]["sha256"]
    assert analysis["quality_gate"]["warnings"] == []
    metrics = analysis["utm_metrics"]
    assert metrics["curve_quality"]["peak_at_planned_end"] is True
    assert metrics["peak_force_N"] == pytest.approx(9000)
    assert metrics["displacement_at_peak_mm"] == pytest.approx(3.)
    assert metrics["full_curve_peak_force_N"] == pytest.approx(12000)
    assert instrument.path.read_bytes() == instrument.csv
    observation = result.data["bo_observation"]
    assert observation["schema"] == "bo_observation.v1"
    assert observation["metric_name"] == "energy_density_50pct_MJ_per_m3"
    assert observation["unit"] == "MJ/m3" and observation["ok_for_bo"]
    # 0–3 mm triangle and 3–25 mm plateau plus half a sample at the drop.
    energy_j = (3 * 9000 / 2 + 22 * 5000 + .1 * (9000 - 5000) / 2) / 1000
    assert metrics["specific_energy_absorption_J_per_g"] == pytest.approx(energy_j / 30.77)
    assert metrics["energy_density_50pct_MJ_per_m3"] == pytest.approx(energy_j / 125)
    assert observation["objective_score"] == pytest.approx(energy_j / 125)
    assert result.data["knowledge_payload"]["metrics"][observation["metric_name"]] == observation["objective_score"]
    assert result.data["experiment_evaluation"]["objective_score"] == observation["objective_score"]
    # Replace with a different, parseable CSV. It must never become a new BO point.
    instrument.path.write_bytes(instrument.csv + b"42.12,1230,35.1,677.5\r\n")
    altered = await AnalysisAgent().run(state.model_copy(deep=True), analysis_ctx)
    assert not altered.success, altered.data["analysis"].get("objective_score")
    assert altered.data["analysis"]["failure_code"] == "QM_MEASUREMENT_EVIDENCE_CHANGED"
    assert not (altered.data.get("bo_observation") or {}).get("ok_for_bo")

@pytest.mark.parametrize("change", ["task", "assignment", "terminal", "old_issue", "pause"])
async def test_pre_staged_requires_this_job_and_no_interrupted_placement(fleet, monkeypatch, change):
    state = admitted(fleet)
    state.current_experiment_spec["workcell_transfer_review"]["pickup_sequence"] = "staged_before_start"
    await position(fleet, state)
    packet = state.run_metadata["specimen_result"]
    if change == "task":
        packet["printer_completion_wait"]["task_id"] = "other"
    elif change == "assignment":
        packet["device_assignment"]["station"] = "printer_right"
    elif change == "terminal":
        packet["printer_completion_wait"]["last_status"]["state"] = "RUNNING"
    elif change == "pause":
        state.is_paused = True
    else:
        state.run_metadata["vision_operator_intervention"] = pickup._placement_request(
            pickup._scope(state)).data["vision_operator_intervention"]
    choose = AsyncMock(return_value={"status": "accepted"})
    monkeypatch.setattr(pickup, "select_vision_tool", choose)
    result = await pickup.delegate(state, SimpleNamespace(tools=SimpleNamespace(has_saved_transfer=lambda: True)), 180_000)
    assert not result.success
    choose.assert_not_awaited()


async def test_pre_staged_uses_real_transfer_without_placement_or_faked_detection(fleet, monkeypatch):
    state = admitted(fleet)
    state.current_experiment_spec["workcell_transfer_review"]["pickup_sequence"] = "staged_before_start"
    cell = await position(fleet, state)
    request = await request_pickup(cell, monkeypatch)
    assert pickup.matches(state, request)
    state.current_experiment_spec["workcell_transfer_review"].pop("pickup_sequence")
    assert not pickup.matches(state, request)
