"""Isolated RS pickup contracts: a plan, an execution receipt and a frame are different facts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
from types import SimpleNamespace as NS

import pytest

from agents.manipulation import saved_task
from agents.manipulation.agent import ManipulationAgent
from agents.vision.agent import VisionAgent
from device_bridges.lerobot import saved_runs
from experiments.device_selection import RS
from orchestrator.state import Mode, OrchestratorState, Stage
from tests.unit.test_vision_agent import _CtxStub


def assigned(side="left"):
    state = OrchestratorState(mode=Mode.LIVE, stage=Stage.VISION, run_id="run", experiment_id="exp")
    task = dict(task_id=f"printer-scale-utm-{side}", revision=12, mode="planning", target="physical")
    route = dict(station="printer_" + side, camera="wrist_" + side, printer="bed1", task=task)
    state.current_experiment_spec = dict(
        specimen_id="s1", mtc_task=task, specimen_size_mm=[50]*3, lerobot_profile_id=RS,
        experiment_devices={"robot": RS}, printer_profile_id="bed1", active_cam_camera_key=route["camera"],
        workcell_transfer_review=dict(run_id="run", specimen_id="s1", task=task, size=[50]*3),
        cas_scale=dict(profile_id="scale", revision=1, session_id="scale-session"), fabrication_route=route)
    state.run_metadata["specimen_result"] = dict(
        specimen_id="s1", ok=True, printer_path="physical_print", print_job_id="job",
        print_result={"published": True}, fabrication_report={"fabrication_outcome":{"location":"a4_workspace"}},
        printer_completion_verified=True,
        device_assignment=dict(printer_profile_id="bed1", station=route["station"], camera_key=route["camera"],
                               action=dict(run_id="run", cycle=0, specimen_id="s1")),
        printer_completion_wait=dict(status="complete", completion_scope="printer_job_only", task_id="job",
                                     run_id="run", loop_id=0, specimen_id="s1"))
    return state


async def observe(state):
    tools = NS(list_tools=lambda: ["lerobot.active_robot_cam.capture", "camera.capture", "lerobot.manipulation.start"],
               call=lambda tool, args: pytest.fail(f"unexpected physical tool: {tool}"))
    return await VisionAgent().run(state, _CtxStub(tools))


def transfer_request(state):
    return saved_task.payload_for(state, state.current_experiment_spec["mtc_task"],
                                  state.run_metadata["specimen_result"], ManipulationAgent()._vision_observation(state))


@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["left", "right"])
async def test_vision_delegates_observation_not_detection_or_camera_motion(side):
    state = assigned(side)
    result = await observe(state)
    assert result.success and result.data["requested_next_stage"] == "manipulation"
    state.latest_observations = result.data["observation"]
    assert not state.latest_observations["transfer_readiness"]["ready"]
    assert "spc_autoejection_confirmation" not in state.latest_observations
    assert result.data["vision_signal"]["status"] == "awaiting_task_observation"
    assert result.data["vision_signal"]["station"] == "printer_" + side
    assert not result.data["vision_signal"]["physical_detection_claimed"]
    from app.workcell_display import project
    assert project(state)["observation"] == "requested"
    state.loop_count += 1
    assert "observation" not in project(state)
    state.loop_count -= 1
    assert result.data["vision_signal"]["producer_agent"] == "vision_agent"
    assert result.data["vision_signal"]["evidence_kind"] == "acquisition_request"
    assert result.data["vision_agent_report"]["camera_health"]["camera_key"] == "wrist_" + side
    assert not saved_task.blockers(state, transfer_request(state))
    state.latest_observations["vision_signal"]["expires_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    assert saved_task.blockers(state, transfer_request(state))


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["assignment", "job", "review", "camera", "execution", "lease", "completion"])
async def test_invalid_rs_route_never_falls_back_to_omx(mismatch):
    state = assigned()
    specimen = state.run_metadata["specimen_result"]
    spec = state.current_experiment_spec
    if mismatch == "assignment":
        specimen["device_assignment"]["station"] = "printer_right"
    elif mismatch == "job":
        specimen["printer_completion_wait"]["task_id"] = "previous"
    elif mismatch == "review":
        spec.pop("workcell_transfer_review")
    elif mismatch == "camera":
        spec["active_cam_camera_key"] = "other"
    elif mismatch == "lease":
        specimen["device_assignment"]["camera_key"] = "another_camera"
    elif mismatch == "completion":
        specimen["printer_completion_verified"] = False
    else:
        specimen["print_result"]["published"] = False
    result = await observe(state)
    assert not result.success and result.data["safe_stop_recommended"]


def test_prediction_is_not_a_vision_handoff():
    state = assigned()
    state.latest_observations = {"source": "wam_prediction", "transfer_readiness": {"ready": True}}
    assert saved_task.blockers(state, transfer_request(state))


@pytest.mark.asyncio
async def test_embedded_request_cannot_be_used_for_a_different_revision_or_job():
    state = assigned()
    state.latest_observations = (await observe(state)).data["observation"]
    request = deepcopy(transfer_request(state))
    request["mtc_task"]["revision"] += 1
    assert saved_task.blockers(state, request)
    request = deepcopy(transfer_request(state))
    request["research"]["print_job_id"] = "another"
    assert saved_task.blockers(state, request)
    request = deepcopy(transfer_request(state))
    request["observation"]["vision_signal"]["source"] = "vla_prediction"
    assert saved_task.blockers(state, request)
    state.latest_observations["source"] = "wam_prediction"
    assert saved_task.blockers(state, transfer_request(state))


@pytest.mark.parametrize("flag", ["port_released", "camera_returned_to_vla"])
def test_camera_bridge_preserves_negative_release(tmp_path, monkeypatch, flag):
    from tests.unit.test_lerobot_bridge import _bridge
    bridge = _bridge(tmp_path)
    monkeypatch.setattr(bridge, "_live_camera_capture", lambda *a, **k: {"ok": True, flag: False})
    result = bridge.camera_test(dict(mode="live", profile_id="fake_omx_ai", device_role="camera",
                                     camera_key="wrist", confirm_live_execute=True, port="/dev/video0"))
    assert not result["ok"]
    assert result[flag] is False and not result["camera_returned_to_vla"]


def test_standalone_active_cam_cannot_take_an_rs_lease():
    state = assigned()
    tools = NS(list_tools=lambda: ["lerobot.active_robot_cam.capture"],
               call=lambda *args: pytest.fail("do not request the OMX robot camera for RS"))
    result = VisionAgent()._attach_lerobot_camera_evidence(state, _CtxStub(tools), {})
    assert result["active_cam_ejection_check"]["status"] == "blocked"


def test_saved_transfer_preflight_describes_embedded_pickup_without_authorizing_it():
    state = assigned()
    result = VisionAgent()._planned_transfer_result(
        state=state, frame_id="frame", specimen=state.run_metadata["specimen_result"], printer_preflight={})
    assert result.data["vision_preflight"]["would_execute_tools"] == []
    assert result.data["vision_preflight"]["planned_task"] == "embedded_pickup"
    assert result.data["observation"]["pickup_target"]["source_location"] == "printer_left"
    assert not result.data["observation"]["transfer_readiness"]["ready"]


@pytest.mark.asyncio
async def test_console_execution_revision_is_part_of_the_xml_digest(monkeypatch):
    from device_bridges.lerobot.providers.rebot.runtime.console.rebot_tasks.model import to_xml
    task = dict(id="sample", schema_version=1, name="Sample", root=dict(id="pick", type="MtcPrinterPick",
        children=[], label="", params=dict(printer="printer_left", arm="left", operation="run")))
    async def fetch(method, path, target):
        assert method == "GET" and path == "/tasks/sample"
        return dict(task=task, revision=12)
    monkeypatch.setattr(saved_runs, "_request", fetch)
    binding = saved_runs.Binding(task_id="sample", revision=12, target="physical", mode="planning")
    def run(revision):
        return dict(xml_sha256=hashlib.sha256(to_xml(task, execution_revision=revision).encode()).hexdigest())
    assert await saved_runs._placement_snapshot(run(12), binding) == task
    assert await saved_runs._placement_snapshot(run(10), binding) is None


def test_camera_false_release_cannot_be_overridden_by_nested_true(tmp_path, monkeypatch):
    monkeypatch.setattr("agents.vision.agent.inspect_specimen_presence_path",
                        lambda *a, **k: {"ok": True, "detected": True})
    state = assigned()
    capture = dict(path="frame.png", port_released=True, camera_returned_to_vla=True)
    response = dict(ok=True, tool="lerobot.camera.test", port_released=False, capture=capture)
    check = VisionAgent()._active_cam_ejection_check(state=state, capture={}, result=response,
                                                     active_camera_key="wrist", run_root=tmp_path)
    assert check["port_released"] is False and not check["spc_autoejection_confirmed"]


def completed_transfer():
    from tests.unit.test_planning_workcell_handoffs import transfer
    _, _, run = transfer()
    terminal = run["snapshot"]["root"]["children"][-1]
    terminal["params"].update(source="held", arm="left")
    terminal["params"]["mtc"]["grasp_profile"] = "weigh_transfer"
    pick = dict(id="pickup", type="MtcTransfer", params=dict(source="printer_left", destination="held_home",
        arm="left", operation="run", vision_backend="graspnet", mtc={"grasp_profile": "held_home"}))
    run["snapshot"]["root"]["children"].insert(0, pick)
    view = dict(id="observe", type="MtcTask", params=dict(operation="run", mtc_task={"group": "left_arm"}))
    run["snapshot"]["root"]["children"].insert(0, view)
    run["node_states"]["observe"] = "SUCCESS"
    run["node_states"]["pickup"] = "SUCCESS"
    run["research"]["print_job_id"] = "job"
    return run


def test_only_executed_pickup_receipt_supports_scoped_placement():
    run = completed_transfer()
    receipt = saved_runs.receipt(run)
    assert receipt.get("pickup_execution", {}).get("station") == "printer_left"
    assert receipt["pickup_execution"]["vision_backend"] == "graspnet"
    for change in ({"source": "printer_right"}, {"operation": "plan"}, {"arm": "right"}):
        other = deepcopy(run)
        other["snapshot"]["root"]["children"][1]["params"].update(change)
        assert "pickup_execution" not in saved_runs.receipt(other)
    run["node_states"]["pickup"] = "SKIPPED"
    assert "pickup_execution" not in saved_runs.receipt(run)


@pytest.mark.parametrize("change", ["missing", "other_arm", "skipped", "plan"])
def test_rs_pickup_requires_the_observation_node_in_the_same_task(change):
    run = completed_transfer()
    children = run["snapshot"]["root"]["children"]
    if change == "missing":
        children.pop(0)
    elif change == "other_arm":
        children[0]["params"]["mtc_task"]["group"] = "right_arm"
    elif change == "plan":
        children[0]["params"]["operation"] = "plan"
    else:
        run["node_states"]["observe"] = "SKIPPED"
    assert "pickup_execution" not in saved_runs.receipt(run)


@pytest.mark.asyncio
async def test_embedded_execution_admits_only_the_matching_utm_camera(monkeypatch):
    from tests.unit.test_planning_workcell_handoffs import finish
    state = assigned()
    state.latest_observations = (await observe(state)).data["observation"]
    payload = transfer_request(state)
    run = completed_transfer()
    run["research"] = dict(payload["research"], target="physical")
    # This exercise stops at the imaging boundary, not the CAS/press gates.
    monkeypatch.setattr("experiments.transfer_mass.capture", lambda *args: [])
    await finish(state, payload, run)
    assert VisionAgent._post_manipulation_completion_requested(state)
    receipt = state.run_metadata["mtc_execution"]["receipt"]
    receipt["node_states"]["observe"] = "SKIPPED"
    assert not VisionAgent._post_manipulation_completion_requested(state)


@pytest.mark.asyncio
async def test_changed_dispatch_during_tare_does_not_start_robot(monkeypatch):
    state = assigned()
    state.latest_observations = (await observe(state)).data["observation"]
    payload = transfer_request(state)
    def changed(*args):
        state.run_metadata["specimen_result"]["print_job_id"] = "other"
        return []
    monkeypatch.setattr("experiments.transfer_mass.capture", changed)
    agent = NS(_call_tool=lambda *args: pytest.fail("stale pickup must not start"))
    result = await saved_task.execute(agent, state, None, payload)
    assert not result["ok"] and "mtc_execution" not in state.run_metadata


@pytest.mark.asyncio
async def test_spc_closes_only_with_matching_saved_execution_and_utm_evidence(monkeypatch):
    from tests.unit.test_planning_workcell_handoffs import finish
    from utils.specimen_execution import sync_specimen_execution_status as sync
    state = assigned()
    specimen = state.run_metadata["specimen_result"]
    specimen["fabrication_report"]["fabrication_outcome"]["requires_after_print_confirmation"] = True
    sync(state, Stage.SPECIMEN, {"specimen_result": specimen})
    result = await observe(state)
    sync(state, Stage.VISION, result.data)
    assert state.agent_status["specimen_agent"].state == "running"
    state.latest_observations = result.data["observation"]
    payload = transfer_request(state)
    run = completed_transfer()
    run["research"] = dict(payload["research"], target="physical")
    monkeypatch.setattr("experiments.transfer_mass.capture", lambda *args: [])
    await finish(state, payload, run)
    action = state.run_metadata["manipulation_result"]
    action.update(handoff_status="ready_for_equipment", completion_status="verified_complete")
    completion = dict(run_id=state.run_id, loop_id=0, session_id=action["session_id"], specimen_id="s1",
                      schema="vision_manipulation_completion.v1", detected=True, ready_to_stop_rollout=True,
                      evidence_path="utm.png", rollout_stopped=True, camera="utm")
    for invalid in ({"session_id": "older"}, {"detected": False}, {"evidence_path": ""}, {"virtualized": True}, {}):
        sync(state, Stage.VISION, dict(transition_decision="vision_equipment_handoff",
             observation={"vision_manipulation_completion": {**completion, **invalid}}))
        status = state.agent_status["specimen_agent"]
        assert status.state == ("running" if invalid else "done")
    assert "ActiveCam" not in status.last_result
    assert not specimen.get("spc_autoejection_confirmed")


@pytest.mark.asyncio
async def test_physical_test_cannot_call_omx_for_rebot():
    state = assigned()
    state.mode = Mode.TEST
    state.current_experiment_spec["printer_test_path"] = "installed_printer"
    result = await observe(state)
    assert not result.success and result.data["safe_stop_recommended"]


@pytest.mark.asyncio
async def test_wrong_console_pickup_route_rejected_before_start(monkeypatch):
    payload = transfer_request(assigned())
    async def read_only(method, path, target, *args):
        assert method == "GET"
        if path == "/status":
            return {"backend": {"research_binding": 1, "mode": "planning", "environment": "physical"}}
        if path == "/runs":
            return {"runs": []}
        assert path == "/tasks/printer-scale-utm-left"
        return {"task": {"id": "wrong"}, "revision": 12}
    monkeypatch.setattr(saved_runs, "_request", read_only)
    with pytest.raises(ValueError):
        await saved_runs._call("start", payload)
