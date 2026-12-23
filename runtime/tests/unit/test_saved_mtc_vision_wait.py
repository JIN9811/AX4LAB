"""No robot or camera is required to replay a completed MTC handoff."""
from datetime import datetime, timezone, timedelta

import pytest
from agents.vision.agent import VisionAgent
from mcp_tools.tool_registry import ToolRegistry
from tests.unit.test_vision_agent import _CtxStub, _state


@pytest.mark.asyncio
async def test_completed_task_without_detection_reobserves_instead_of_stopping_robot(tmp_path, monkeypatch):
    tools = ToolRegistry()
    state = _state()
    session = "saved-task"
    monkeypatch.setattr(VisionAgent, "_repo_root", staticmethod(lambda: tmp_path))
    interlock = dict(schema="post_place_interlock.v1", session_id=session, robot_run_id=session,
                     ungrasping_seen=True, home_after_ungrasping=True, ready_for_utm_snapshot=True)
    monkeypatch.setattr("agents.manipulation.saved_task.placement_context",
                        lambda s, sid: interlock if s is state and sid == session else {})
    state.run_metadata["manipulation_result"] = dict(
        ok=True, session_id=session, workflow="saved_mtc", post_place_interlock=interlock,
        handoff_status="needs_post_place_vision", completion_status="reported_complete")
    state.run_metadata["robot_task_result"] = dict(
        schema="robot_task_result.v1", rollout_session_id=session, post_place_interlock=interlock,
        handoff_status="needs_post_place_vision", completion_status="reported_complete")
    start = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    state.run_metadata["vision_operator_intervention"] = dict(
        schema="vision_operator_intervention.v1", run_id=state.run_id, checkpoint="utm_post_place",
        status="retrying", retry_started_at=start, retry_deadline_at=start, retry_count=3,
        rollout_session_id=session)
    image = tmp_path / "empty.png"
    image.write_bytes(b"utm-empty")
    tools.register("lerobot.rollout.stop", lambda _: pytest.fail("no live rollout"))
    tools.register("vision.utm_specimen_presence.capture", lambda data: dict(
        ok=True, tool="vision.utm_specimen_presence.capture", schema="vision_utm_specimen_presence.v1",
        status="not_detected", detected=False, source="utm_ros_frame", frame_id=data["frame_id"],
        annotated_frame_path=str(image), raw_frame_path=str(image), confidence=0.0, width=160, height=120,
        session_id=data["session_id"], specimen_id=data["specimen_id"]))
    result = await VisionAgent().run(state, _CtxStub(tools))
    assert result.success and result.data["requested_next_stage"] == "vision"
    assert result.data["transition_decision"] == "vision_utm_monitoring"
    retry = result.data["vision_operator_intervention"]
    assert retry["status"] == "retrying" and retry["retry_count"] == 4
    assert retry["retry_started_at"] == start and not retry["retry_deadline_at"]
    assert result.data["observation"]["vision_manipulation_completion"]["detected"] is False
