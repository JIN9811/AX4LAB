"""Filter compensated transport and observation failures using fresh evidence."""

from __future__ import annotations

from typing import Any


def _runtime_mode(*, payload: dict[str, Any], state: Any) -> str:
    execution = payload.get("execution") if isinstance(payload.get("execution"), dict) else {}
    value = payload.get("runtime_mode") or payload.get("mode") or execution.get("mode")
    if value is None:
        state_mode = getattr(state, "mode", None)
        value = getattr(state_mode, "value", state_mode)
    return str(value or "test").strip().lower()


def _candidate_parameters(payload: dict[str, Any]) -> dict[str, Any]:
    candidate = payload.get("candidate") if isinstance(payload.get("candidate"), dict) else {}
    params = candidate.get("parameters") if isinstance(candidate.get("parameters"), dict) else {}
    return dict(params) if params else {}


def _is_non_actuating(payload: dict[str, Any]) -> bool:
    execution = payload.get("execution") if isinstance(payload.get("execution"), dict) else {}
    if payload.get("dry_run") is True or execution.get("dry_run") is True:
        return True
    if payload.get("non_actuating") is True:
        return True
    if str(payload.get("test_printer_transport") or "").lower() == "virtual":
        return True
    return False


def _filter_expected_non_actuating_print_alarms(
    alarms: list[dict[str, Any]],
    *,
    payload: dict[str, Any],
    state: Any,
) -> list[dict[str, Any]]:
    """Suppress expected print-disabled markers for dry-run/virtual/test printer checks.

    A disabled start command is a safety violation only when an actual physical
    print was requested. In TEST/virtual/dry-run paths it is evidence that the
    bridge reached the print gate without actuating the printer.
    """
    if not alarms or not _is_expected_non_actuating_print_payload(payload=payload, state=state):
        return alarms
    expected_codes = {"START_PRINT_DISABLED", "AUTO_EJECT_DISABLED", "NOT_ENABLED"}
    filtered: list[dict[str, Any]] = []
    for alarm in alarms:
        reason = str(alarm.get("reason_code") or "").upper()
        message = str(alarm.get("message") or "").upper()
        if reason in expected_codes or any(code in message for code in expected_codes):
            continue
        filtered.append(alarm)
    return filtered


def _physical_http_print_ftps_paths(payload: dict[str, Any]) -> set[str]:
    """Locate unused FTPS diagnostics within verified HTTP print results.

    Evidence must belong to the same bridge result and artifact, not an earlier
    job elsewhere in the payload. Merely publishing a command is insufficient.
    """
    paths: set[str] = set()

    def walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            def mapping(key: str, parent: dict = value) -> dict:
                item = parent.get(key)
                return item if isinstance(item, dict) else {}

            upload = mapping("upload")
            printed = mapping("print_result")
            start = mapping("start", printed)
            observed = mapping("post_publish_status", printed)
            url = str(upload.get("url") or "")
            if (
                value.get("ok") is True and not value.get("failure_code")
                and str(value.get("status") or "").upper() in {
                    "PRINT_STARTED", "TEST_PRINTER_EJECTION_PROJECT_STARTED",
                    "TEST_PRINTER_EJECTION_PROJECT_COMPLETED",
                }
                and mapping("mqtt_snapshot").get("ok") is True
                and upload.get("ok") is True and upload.get("route") == "http_artifact"
                and url.startswith(("http://", "https://"))
                and printed.get("ok") is True and not printed.get("failure_code")
                and printed.get("published") is True
                and start.get("ok") is True and start.get("published") is True
                and start.get("command") == "project_file" and start.get("url") == url
                and observed.get("status") in {"running", "completed"}
                and not observed.get("failure_code")
            ):
                paths.add(f"{path}.ftps_probe")
                steps = value.get("step_trace")
                for index, step in enumerate(steps if isinstance(steps, list) else []):
                    if (isinstance(step, dict) and step.get("step") == "BAMBU_FTPS_STORAGE"
                            and not step.get("failure_code") and not step.get("error_code")):
                        paths.add(f"{path}.step_trace[{index}]")
            for key, child in value.items():
                if key not in {"raw", "raw_output", "prompt"}:
                    walk(child, f"{path}.{key}")
            # experiment.evaluate projects the bridge trace at its own level.
            # Only compensate an exact copy of this successful child result.
            bridge = mapping("bridge_result")
            if (value.get("ok") is True and not value.get("failure_code")
                    and f"{path}.bridge_result.ftps_probe" in paths
                    and isinstance(value.get("step_trace"), list)
                    and value["step_trace"] == bridge.get("step_trace")):
                for index in range(len(value["step_trace"])):
                    if f"{path}.bridge_result.step_trace[{index}]" in paths:
                        paths.add(f"{path}.step_trace[{index}]")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]")

    walk(payload, "payload")
    return paths


def _filter_compensated_bambu_transport_alarms(
    alarms: list[dict[str, Any]],
    *,
    payload: dict[str, Any],
) -> list[dict[str, Any]]:
    """Suppress Bambu FTPS blockers once the HTTP artifact start path succeeded.

    The Bambu bridge can intentionally fall back from FTPS to a printer-fetchable
    HTTP artifact URL. In that state FTPS remains a recorded warning for the SPC
    report, but it must not block downstream robot rollout tools.
    """
    physical_paths = _physical_http_print_ftps_paths(payload) if alarms else set()
    alarms = [alarm for alarm in alarms if not (
        alarm.get("source_path") in physical_paths
        and alarm.get("reason_code") in {
            "BAMBU_FTPS_PROBE_FAILED", "BAMBU_FTPS_TOO_MANY_CONNECTIONS",
            "CONTRACT_SCHEMA_INVALID", "RESULT_NOT_OK",
        }
        and alarm.get("severity") != "critical"
    )]
    if not alarms or not _has_bambu_http_artifact_handoff(payload):
        return alarms
    compensated_codes = {
        "BAMBU_FTPS_PROBE_FAILED",
        "BAMBU_FTPS_TOO_MANY_CONNECTIONS",
        "BAMBU_PROJECT_FILE_START_FAILED",
    }
    filtered: list[dict[str, Any]] = []
    for alarm in alarms:
        reason = str(alarm.get("reason_code") or "").upper()
        message = str(alarm.get("message") or "").upper()
        source = str(alarm.get("source_path") or "").lower()
        if reason in compensated_codes:
            continue
        if any(code in message for code in compensated_codes):
            continue
        if (
            reason == "CONTRACT_SCHEMA_INVALID"
            and "specimen" in source
            and ("build_timeline" in source or "spc_readiness" in source or "print_result" in source)
            and ("BLOCKED" in message or "FAILED" in message)
        ):
            continue
        filtered.append(alarm)
    return filtered


def _filter_completed_printer_wait_handoff_alarms(
    alarms: list[dict[str, Any]],
    *,
    payload: dict[str, Any],
) -> list[dict[str, Any]]:
    """Suppress stale printer wait samples after SPC has produced a robot-ready handoff.

    printer_completion_wait stores the status polling history. Bambu can report
    transient HMS/project states such as 131184 while the same SPC report also
    records a completed wait and active-cam ejection confirmation. Those samples
    are useful evidence, but they must not block the downstream robot rollout.
    """
    if not alarms or not _has_completed_printer_handoff_for_robot_rollout(payload):
        return alarms
    filtered: list[dict[str, Any]] = []
    for alarm in alarms:
        source = str(alarm.get("source_path") or "").lower()
        reason = str(alarm.get("reason_code") or "").upper()
        message = str(alarm.get("message") or "").lower()
        if "printer_completion_wait" in source and (
            reason in {
                "131184",
                "BAMBU_MQTT_REPORT_NOT_FRESH",
                "BAMBU_MQTT_REPORT_TIMEOUT",
                "CONTRACT_SCHEMA_INVALID",
                "HEARTBEAT_LOST",
                "RESULT_NOT_OK",
            }
            or "printer job completed before vision handoff" in message
            or "printer job is still active" in message
        ):
            continue
        filtered.append(alarm)
    return filtered


def _filter_compensated_active_cam_pose_snapshot_alarms(
    alarms: list[dict[str, Any]],
    *,
    payload: dict[str, Any],
    stage: str,
    phase: str,
) -> list[dict[str, Any]]:
    """Do not block SPC-to-VLA handoff on auxiliary pose-snapshot failure after active-cam confirmation."""
    if not alarms or str(stage or "").lower() != "vision" or str(phase or "").lower() != "post":
        return alarms
    if not _has_confirmed_active_cam_ejection(payload):
        return alarms
    filtered: list[dict[str, Any]] = []
    for alarm in alarms:
        source = str(alarm.get("source_path") or "").lower()
        reason = str(alarm.get("reason_code") or "").upper()
        if "specimen_pose_result" in source and reason in {"MISSING_REQUIRED_INPUT", "CONTRACT_SCHEMA_INVALID", "RESULT_NOT_OK"}:
            continue
        filtered.append(alarm)
    return filtered


def _filter_recovered_utm_frame_attempt_alarms(
    alarms: list[dict[str, Any]],
    *,
    payload: dict[str, Any],
    stage: str,
    phase: str,
) -> list[dict[str, Any]]:
    """Discard only superseded topic timeouts within the same successful frame read."""
    if stage != "vision" or phase != "post":
        return alarms
    observation = payload.get("observation")
    observation = observation if isinstance(observation, dict) else {}
    verification = payload.get("utm_verification_2")
    record = verification.get("record") if isinstance(verification, dict) else None
    recovered_paths: set[str] = set()
    # Placement (V1) and post-clearance (V2) own separate capture histories.
    # A successful read can supersede only timeouts in that exact history.
    captures = [
        ("payload.observation.raw_capture", observation.get("raw_capture")),
        ("payload.observation.utm_clear_verification", observation.get("utm_clear_verification")),
        ("payload.utm_verification_2.record.evidence", record.get("evidence") if isinstance(record, dict) else None),
    ]
    for capture_path, capture in captures:
        frame = capture.get("frame_capture") if isinstance(capture, dict) else None
        if not isinstance(frame, dict) or not (
            capture.get("ok") is True and frame.get("ok") is True and frame.get("frame_available") is True
        ):
            continue
        attempts = frame.get("attempts")
        if not isinstance(attempts, list) or not attempts:
            continue
        final = attempts[-1]
        if not isinstance(final, dict) or not (
            final.get("ok") is True and not final.get("failure_code")
            and frame.get("topic") and final.get("topic") == frame["topic"]
        ):
            continue
        recovered_paths.update(
            f"{capture_path}.frame_capture.attempts[{index}]"
            for index, attempt in enumerate(attempts[:-1])
            if isinstance(attempt, dict) and attempt.get("failure_code") == "ROS_IMAGE_TIMEOUT"
        )
    return [alarm for alarm in alarms if not (
        alarm.get("source_path") in recovered_paths and alarm.get("reason_code") == "ROS_IMAGE_TIMEOUT"
    )]


def _filter_utm_retry_with_valid_frame_alarms(
    alarms: list[dict[str, Any]],
    *,
    payload: dict[str, Any],
    stage: str,
    phase: str,
) -> list[dict[str, Any]]:
    """Keep a valid UTM non-detection retry in the robot/Vision monitoring loop."""
    if not alarms or str(stage or "").lower() != "vision" or str(phase or "").lower() != "post":
        return alarms
    intervention = payload.get("vision_operator_intervention")
    if not (
        isinstance(intervention, dict)
        and intervention.get("schema") == "vision_operator_intervention.v1"
        and intervention.get("checkpoint") == "utm_post_place"
        and intervention.get("status") in {"retrying", "waiting_for_specimen"}
        and intervention.get("reason") == "specimen_not_detected"
    ):
        return alarms
    observation = payload.get("observation") if isinstance(payload.get("observation"), dict) else {}
    capture = observation.get("raw_capture") if isinstance(observation.get("raw_capture"), dict) else {}
    frame_capture = capture.get("frame_capture") if isinstance(capture.get("frame_capture"), dict) else {}
    valid_frame = bool(
        capture.get("ok")
        and capture.get("detected") is False
        and frame_capture.get("ok")
        and frame_capture.get("frame_available")
    )
    if not valid_frame:
        return alarms

    filtered: list[dict[str, Any]] = []
    for alarm in alarms:
        source = str(alarm.get("source_path") or "").lower()
        reason = str(alarm.get("reason_code") or "").upper()
        if source.startswith("payload.observation.raw_capture"):
            if reason == "SPECIMEN_NOT_DETECTED":
                continue
            if reason == "ROS_IMAGE_TIMEOUT" and ".frame_capture.attempts" in source:
                continue
        filtered.append(alarm)
    return filtered


def _has_confirmed_active_cam_ejection(value: Any) -> bool:
    confirmed = False
    returned = False

    def walk(item: Any) -> None:
        nonlocal confirmed, returned
        if isinstance(item, dict):
            if item.get("spc_autoejection_confirmed") is True or item.get("confirmed") is True:
                confirmed = True
            if item.get("camera_returned_to_vla") is True or str(item.get("camera_owner_after") or "").lower() == "vla_runtime":
                returned = True
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return confirmed and returned


def _has_completed_printer_handoff_for_robot_rollout(value: Any) -> bool:
    seen_complete_wait = False
    seen_active_cam = _has_confirmed_active_cam_ejection(value)

    def walk(item: Any) -> None:
        nonlocal seen_complete_wait
        if isinstance(item, dict):
            wait = item.get("printer_completion_wait")
            if isinstance(wait, dict):
                status = str(wait.get("status") or wait.get("handoff_status") or "").strip().lower()
                if status in {"complete", "completed", "done", "success", "confirmed"}:
                    seen_complete_wait = True
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return (seen_complete_wait or _has_bambu_http_artifact_handoff(value)) and seen_active_cam


def _has_bambu_http_artifact_handoff(value: Any) -> bool:
    markers = {
        "test_printer_ejection_project_started",
        "test_printer_started_then_stopped",
        "test_printer_published_then_stopped",
        "TEST_PRINTER_EJECTION_PROJECT_STARTED",
        "TEST_PRINTER_STARTED_THEN_STOPPED",
        "TEST_PRINTER_PUBLISHED_THEN_STOPPED",
    }
    seen_gate = False
    seen_artifact = False
    seen_start = False
    seen_stop = False

    def walk(item: Any) -> None:
        nonlocal seen_gate, seen_artifact, seen_start, seen_stop
        if isinstance(item, dict):
            status = str(item.get("status") or item.get("state") or item.get("preprint_gate_state") or "")
            if status in markers or status.lower() in markers:
                seen_gate = True
            route = str(item.get("route") or item.get("upload_route") or "").lower()
            detail = str(item.get("detail") or item.get("url") or item.get("remote_path") or "")
            step = str(item.get("step") or item.get("queue_id") or "").upper()
            if route == "http_artifact" or step == "BAMBU_ARTIFACT_ROUTE" or "printer-artifacts" in detail:
                if str(item.get("status") or "").lower() in {"", "ok", "ready", "http_artifact_ready", "published"} or item.get("ok") is True:
                    seen_artifact = True
            if step in {"BAMBU_START_PUBLISH", "START"} or str(item.get("command") or "").lower() == "project_file":
                if str(item.get("status") or "").lower() in {"published", "started", "ok"} or item.get("published") is True or item.get("ok") is True:
                    seen_start = True
            if step in {"BAMBU_STOP_AFTER_START", "STOP"} or str(item.get("command") or "").lower() == "stop":
                if str(item.get("status") or "").lower() in {"published", "stopped", "ok"} or item.get("published") is True or item.get("ok") is True:
                    seen_stop = True
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return seen_artifact and seen_start and (seen_gate or seen_stop)


def _is_expected_non_actuating_print_payload(*, payload: dict[str, Any], state: Any) -> bool:
    mode = _runtime_mode(payload=payload, state=state)
    if mode in {"test", "virtual", "dry_run"}:
        return True
    if _is_non_actuating(payload):
        return True
    if _contains_expected_print_status(payload):
        return True
    return False


def _contains_expected_print_status(value: Any) -> bool:
    if isinstance(value, dict):
        status = str(value.get("status") or value.get("printer_prepare_status") or value.get("handoff_status") or "").lower()
        if status in {"simulated_printed", "virtual_finished", "dry_run", "prepared"}:
            return True
        mode = str(value.get("mode") or value.get("runtime_mode") or value.get("printer_mode") or "").lower()
        if mode in {"test", "virtual", "test_printer_live_virtual"}:
            return True
        if value.get("dry_run") is True or value.get("non_actuating") is True:
            return True
        return any(_contains_expected_print_status(child) for key, child in value.items() if key not in {"raw", "raw_output", "prompt"})
    if isinstance(value, list):
        return any(_contains_expected_print_status(child) for child in value)
    return False


def _bool_any(payload: dict[str, Any], keys: tuple[str, ...]) -> bool:
    for key in keys:
        if bool(payload.get(key)):
            return True
    return False


def _has_any(payload: dict[str, Any], keys: tuple[str, ...]) -> bool:
    for key in keys:
        value = payload.get(key)
        if value not in (None, "", {}, []):
            return True
    return False
