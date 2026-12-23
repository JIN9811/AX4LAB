"""A confirmed platen view measures segment area, not camera accuracy or the printer."""

import pytest
from PIL import Image, ImageDraw

from agents.vision.agent import VisionAgent
from policies.guardian_gate import _collect_alarm_signals
from tests.unit.test_vision_agent import _state
from utils.utm_specimen_presence import _inspect_specimen_presence_image


def observe(tmp_path, patch=None):
    state = _state()
    state.run_metadata["manipulation_result"] = dict(
        workflow="saved_mtc",
        ok=True,
        session_id="session-1",
        handoff_status="needs_post_place_vision",
        completion_status="reported_complete",
        execution_evidence={"observed": True},
    )
    state.run_metadata["robot_task_result"] = dict(
        handoff_status="needs_post_place_vision", completion_status="reported_complete"
    )
    state.current_experiment_spec["specimen_id"] = "specimen-001"
    image = Image.new("RGB", (640, 480), (70, 70, 70))
    ImageDraw.Draw(image).rectangle([245, 203, 320, 282], fill=(200, 22, 25))
    capture = _inspect_specimen_presence_image(
        image,
        output_dir=tmp_path / "capture",
        specimen_id="specimen-001",
        frame_id="test-utm",
        roi_normalized=(0.29, 0.36, 0.622, 0.613),
        platen_placement=True,
    )
    assert capture["detected"] and 0.05 < capture["confidence"] < 0.16
    capture.update(
        source="utm_ros_raw_frame",
        camera_key="utm",
        session_id="session-1",
        purpose="utm_placement_verification",
        tool="vision.utm_specimen_presence.capture",
        virtualized=False,
        pose_confidence=capture["confidence"],
    )
    if patch:
        capture.update(patch)
    return VisionAgent()._transfer_observation(state, capture, run_root=tmp_path / "runs")


def test_confirmed_segmentation_is_labeled_on_the_correct_station(tmp_path):
    payload = observe(tmp_path)
    observation = payload["observation"]
    report = observation["vision_report"]
    assert report["task"] == "post_manipulation_utm_verification"
    assert payload["requested_next_stage"] == "equipment"
    assert observation["vision_manipulation_completion"]["ready_to_stop_rollout"]
    assert report["model_backend"]["mode"] == "color_segmentation"
    assert report["model_backend"]["degraded_to"] == "none"
    assert not report["model_backend"].get("dino_model_id")
    assert set(d["zone"] for d in report["detections"]) == {"utm_platen"}
    assert "specimen_on_utm_platen" in {e["event_type"] for e in report["events"]}
    assert not any(
        "basket" in e["event_type"] or "printer" in e["event_type"] for e in report["events"]
    )
    for zone in (
        "printer_bed",
        "robot_gripper",
        "robot_workspace",
        "ejection_basket",
        "utm_screen",
    ):
        assert report["zones"][zone]["state"] == "unknown" and not report["zones"][zone].get(
            "clear"
        )
    assert not any(
        s["signal"] == "robot_workspace_clear" and s["value"] for s in report["agent_signals"]
    )
    assert not report["safety_anomaly"]["low_confidence"]
    assert report["safety_anomaly"]["confidence_assessed"] is False
    assert observation["raw_capture"]["confidence"] == pytest.approx(
        round(observation["raw_capture"]["contour_area_px"] * 6 / (640 * 480), 4)
    )
    assert observation["raw_capture"]["confidence_basis"] == "scaled_frame_area"
    progress = payload["vision_agent_report"]["agentic_progress"]
    assert [s["id"] for s in progress["steps"]] == ["capture", "utm_confirmation", "handoff"]
    assert "1.98% of frame" in progress["steps"][1]["detail"]
    assert progress["steps"][-1]["detail"] == "vision_equipment_handoff"
    assert payload["vision_agent_report"]["pose_estimation"]["pose_measured"] is False
    assert payload["vision_agent_report"]["pose_estimation"]["ready"] is False
    assert "1.98% of frame" in VisionAgent()._scene_svg(
        report["zones"], [], observation_id="present"
    )
    assert observation["vision_signal"]["next_action"] == "vision_equipment_handoff"
    assert "equipment_agent" in observation["vision_signal"]["consumer_agent"]
    assert not any(
        "pickup_ready" in d.get("rationale", "")
        for d in report.get("decisions", payload["decisions"])
    )
    assert not any(
        x["signal"] == "data_quality_low" and x["value"] for x in report["agent_signals"]
    )
    assert _collect_alarm_signals(payload) == []


@pytest.mark.parametrize(
    "patch",
    [
        {"detector": "another_detector"},
        {"confidence": 0.15, "pose_confidence": 0.15},
        {"pose_confidence": 0.13},
        {"contour_area_px": 0.0},
        {"width": None},
        {"center_px": [20, 30]},
        {"roi_xyxy": []},
        {"bbox_xyxy": [1, 2]},
        {"bbox_xyxy": [1, 2, 3, 4]},
        {"detector": "unknown", "confidence_basis": "scaled_frame_area"},
        {"status": "unknown", "failure_code": "UTM_PLATEN_EDGE_OVERLAP"},
    ],
)
def test_bad_basis_and_independent_confidence_are_not_exempt(tmp_path, patch):
    payload = observe(tmp_path, patch)
    assert any(x["reason_code"] == "VISION_CONFIDENCE_LOW" for x in _collect_alarm_signals(payload))


def test_unrelated_anomaly_stays_visible_even_in_a_qualified_observation(tmp_path):
    packet = observe(tmp_path)
    zone = packet["vision_report"]["zones"]["utm_platen"]
    zone["confidence"] = 0.003
    packet["other"] = {
        "status": "failed",
        "confidence": 0.2,
        "failure_code": "CAMERA_TIMEOUT",
        "confidence_basis": "scaled_frame_area",
        "blocks_workflow": True,
    }
    rows = _collect_alarm_signals(packet)
    assert any(
        x["reason_code"] == "VISION_CONFIDENCE_LOW" and "utm_platen" in x["source_path"]
        for x in rows
    )
    assert any(
        x["reason_code"] == "VISION_CONFIDENCE_LOW" and ".other." in x["source_path"] for x in rows
    )
    assert any(x["severity"] == "blocking" and "other" in x["source_path"] for x in rows)


def test_missing_frame_evidence_cannot_enable_handoff(tmp_path):
    packet = observe(tmp_path, dict(annotated_frame_path="", raw_frame_path="", frame_path=""))
    assert not packet["observation"]["transfer_readiness"]["ready"]
    assert packet["requested_next_stage"] == "vision"
    assert _collect_alarm_signals(packet)
