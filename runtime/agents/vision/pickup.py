"""Separate a camera lease, a task-owned acquisition request and measured evidence."""
from datetime import datetime, timedelta, timezone

from agents.base_agent import AgentResult
from agents.vision.decision import blocked_decision_result, select_vision_tool
from experiments.device_selection import RS, RS_VARIANTS
from experiments.transfer_mass import WEIGH, job_id
from experiments.workcell import ROUTES
from orchestrator.state import Mode


def task_owned(spec):
    """Never send a pinned RS printer job to the OMX pose/capture/return driver."""
    task = spec.get("mtc_task")
    return (spec.get("lerobot_profile_id") in RS_VARIANTS
            or spec.get("robot_profile_id") in RS_VARIANTS
            or (spec.get("experiment_devices") or {}).get("robot") in RS_VARIANTS
            or isinstance(task, dict) and task.get("task_id") in WEIGH)


def standalone_capture(ctx, spec, *, active, camera_key, runtime_mode, confirmed):
    """OMX owns pose/capture/return. A passive camera test owns no robot movement."""
    name = "lerobot.active_robot_cam.capture" if active else "lerobot.camera.test"
    if runtime_mode == "live" and task_owned(spec):
        return {"ok": False, "tool": name, "failure_code": "RS_EMBEDDED_CAMERA_REQUIRED"}
    payload = dict(mode=runtime_mode, runtime_mode=runtime_mode, camera_key=camera_key,
                   profile_id=str(spec.get("lerobot_profile_id") or spec.get("robot_profile_id") or ""),
                   confirm_live_execute=confirmed or runtime_mode == "live",
                   reason="spc_autoejection_verification" if active else "vision_camera_evidence")
    if active:
        # The calibrated OMX workspace ROI does not apply to the top camera.
        payload.update(active_robot_cam_camera_priority="d405", active_robot_cam_d455f_fallback_enabled=False)
    try:
        return ctx.tools.call(name, payload)
    except Exception as exc:
        return {"ok": False, "tool": name, "failure_code": exc.__class__.__name__, "message": str(exc)}


def camera_release(result, capture, driver):
    # Parent-process exit verification supersedes provisional child flags. A
    # negative final claim cannot be overwritten by a nested positive claim.
    def flag(key, default=False):
        values = [item[key] for item in (result, capture) if key in item]
        if not values:
            values = [driver.get(key, default)]
        return all(value is True for value in values)

    released = flag("port_released")
    owner = result.get("camera_owner_after") or capture.get("camera_owner_after") or driver.get("camera_owner_after") or ""
    returned = released and flag("camera_returned_to_vla", owner == "vla_runtime")
    return released, returned, owner


def _scope(state):
    """Match review, route, dispatch and terminal printer receipt before delegation."""
    spec = state.current_experiment_spec
    specimen = state.run_metadata.get("specimen_result") or {}
    review = spec.get("workcell_transfer_review") or {}
    route = spec.get("fabrication_route") or {}
    task = spec.get("mtc_task") or {}
    assignment = specimen.get("device_assignment") or {}
    action = assignment.get("action") or {}
    receipt = specimen.get("printer_completion_wait") or {}
    printer, station, camera = (route.get(key) for key in ("printer", "station", "camera"))
    identity, job = spec.get("specimen_id"), job_id(specimen)
    if not (state.mode == Mode.LIVE and spec.get("lerobot_profile_id") == RS
            and (spec.get("experiment_devices") or {}).get("robot") == RS
            and task.get("task_id") in WEIGH and task.get("target") == "physical" and task.get("mode") == "planning"
            and type(task.get("revision")) is int and task["revision"] > 0
            and task == route.get("task") == review.get("task") and spec.get("cas_scale")
            and review.get("size") and review["size"] == spec.get("specimen_size_mm")
            and printer and printer == assignment.get("printer_profile_id") == spec.get("printer_profile_id")
            and station and station == assignment.get("station") == ROUTES[task["task_id"]]
            and camera and camera == spec.get("active_cam_camera_key") == assignment.get("camera_key")
            and identity and identity == review.get("specimen_id") == specimen.get("specimen_id")
            == action.get("specimen_id") == receipt.get("specimen_id")
            and state.run_id == review.get("run_id") == action.get("run_id") == receipt.get("run_id")
            and state.loop_count == action.get("cycle") == receipt.get("loop_id")
            and specimen.get("ok") is True and not specimen.get("requires_operator_input")
            and specimen.get("printer_completion_verified") is True
            and (specimen.get("print_result") or {}).get("published") is True
            and job and job == str(receipt.get("task_id") or "")
            and receipt.get("status") == "complete" and receipt.get("completion_scope") == "printer_job_only"):
        return None
    return dict(run_id=state.run_id, experiment_id=state.experiment_id, loop_id=state.loop_count,
                specimen_id=identity, print_job_id=job, station=station, camera_key=camera,
                printer_profile_id=printer, task_id=task["task_id"], revision=task["revision"])


async def delegate(state, ctx, ttl_ms):
    """Vision selects acquisition. MAN owns the existing task, including its own camera."""
    scope = _scope(state)
    blocked = {"status": "blocked", "failure_code": "RS_PICKUP_REVIEW_REQUIRED"}
    if not scope or "lerobot.manipulation.start" not in ctx.tools.list_tools():
        return blocked_decision_result(blocked)
    decision = await select_vision_tool(state, ctx, "embedded_pickup")
    if decision.get("status") != "accepted":
        return blocked_decision_result(decision)
    if state.is_paused or scope != _scope(state):
        return blocked_decision_result(blocked)
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(milliseconds=ttl_ms)).isoformat()
    status = "awaiting_task_observation"
    identifier = f"pickup-{scope['run_id']}-{scope['loop_id']}-{scope['specimen_id']}"
    signal = dict(scope, schema="vision_signal.v1", status=status, signal_id=identifier,
                  source="vision_agent", producer_agent="vision_agent", consumer_agent=["manipulation_agent"],
                  created_at=now.isoformat(), expires_at=expiry, evidence_kind="acquisition_request",
                  capture_performed=False, physical_detection_claimed=False)
    camera = dict(source="saved_mtc", camera_key=scope["camera_key"], status=status, capture_performed=False)
    readiness = dict(ready=False, status=status, expires_at=expiry, physical_observation_performed=False)
    report = dict(schema="vision_report.v1", observation_id=identifier, status=status, camera_source=camera,
                  transfer_readiness=readiness, signal_board=[])
    agent_report = dict(schema="vision_agent_report.v1", status=status, camera_health=camera,
                        transfer_readiness=readiness, handoff_recommendations=dict(
                            status=status, recommended_next_agent="manipulation_agent"))
    observation = dict(specimen_id=scope["specimen_id"], source="saved_mtc", observation_id=identifier,
                       vision_signal=signal, transfer_readiness=readiness, vision_report=report,
                       pickup_target=dict(source_location=scope["station"], target_location="utm_platen"))
    return AgentResult(success=True, summary="Pickup observation assigned to the reviewed transfer task.",
        data=dict(observation=observation, vision_signal=signal, handoff_packet=signal,
                  vision_tool_decision=decision, vision_report=report, vision_agent_report=agent_report,
                  requested_next_stage="manipulation",
                  transition_decision="vision_manipulation_handoff"), next_hint="manipulation")


def matches(state, request):
    """Only a current VIS request can start the embedded observation, never a prediction."""
    scope = _scope(state)
    signal = (request.get("observation") or {}).get("vision_signal") or {}
    research = request.get("research") or {}
    try:
        expiry = datetime.fromisoformat(signal["expires_at"])
        current = expiry > datetime.now(timezone.utc)
    except (ValueError, KeyError, TypeError):
        return False
    return bool(current and scope and signal.get("source") == "vision_agent"
                and signal.get("producer_agent") == "vision_agent" and signal.get("capture_performed") is False
                and signal.get("evidence_kind") == "acquisition_request"
                and (state.latest_observations or {}).get("source") == "saved_mtc"
                and request.get("mtc_task") == state.current_experiment_spec.get("mtc_task")
                and all(research.get(k) == scope[k] for k in ("run_id", "experiment_id", "specimen_id", "print_job_id"))
                and research.get("loop_id") == f"loop-{state.loop_count}"
                and signal.get("status") == "awaiting_task_observation"
                and signal.get("physical_detection_claimed") is False
                and signal == (state.latest_observations or {}).get("vision_signal")
                and all(signal.get(k) == value for k, value in scope.items()))
