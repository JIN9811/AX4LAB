"""Printer start: AX4LAB web interface."""

from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI
from device_bridges.bambu_bridge import BambuConnectionMemory, PrinterDeviceBridgeManager
from device_bridges.printer_fleet.instances import LAN
from app.printer_requests import PrinterStartGateRequest
from app.routes.printer_profiles import _record_manual_printer, _reserve_manual_printer


def _bambu_start_gate_blockers(
    *,
    draft: dict[str, object],
    prepare_result: dict[str, object],
    operator_confirmed: bool,
    guardian_approved: bool,
    dry_run: bool,
) -> tuple[list[str], dict[str, object]]:
    """Return deterministic publish blockers for Bambu start-command preflight."""
    device_screen = prepare_result.get("device_screen") if isinstance(prepare_result.get("device_screen"), dict) else {}
    actions = device_screen.get("actions") if isinstance(device_screen.get("actions"), dict) else {}
    preprint_gate = prepare_result.get("preprint_gate") if isinstance(prepare_result.get("preprint_gate"), dict) else {}
    checks = preprint_gate.get("checks") if isinstance(preprint_gate.get("checks"), dict) else {}
    blockers: list[str] = []

    def add(code: str) -> None:
        if code and code not in blockers:
            blockers.append(code)

    if not draft.get("ok"):
        add(str(draft.get("failure_code") or "BAMBU_START_DRAFT_INVALID"))
    requested_material = draft.get("material_selection") or {}
    prepared_material = prepare_result.get("material_selection") or {}
    if requested_material.get("enabled") or prepared_material.get("enabled"):
        if (not requested_material.get("ok") or not prepared_material.get("ok")
                or requested_material.get("ams_mapping") != prepared_material.get("ams_mapping")
                or requested_material.get("slot_id") != prepared_material.get("slot_id")
                or not requested_material.get("artifact_material_verified")
                or not prepared_material.get("artifact_material_verified")):
            add("BAMBU_MATERIAL_SELECTION_CHANGED")
    for code in preprint_gate.get("blockers", []) if isinstance(preprint_gate.get("blockers"), list) else []:
        add(str(code))
    if dry_run:
        add("BAMBU_START_DRY_RUN")
    if not operator_confirmed:
        add("BAMBU_OPERATOR_CONFIRMATION_REQUIRED")
    if not guardian_approved:
        add("BAMBU_GUARDIAN_APPROVAL_REQUIRED")
    if not bool(actions.get("can_start_print", False)):
        add("BAMBU_DEVICE_SCREEN_START_DISABLED")

    required_check_codes = {
        "mqtt_authenticated_or_virtual": "BAMBU_MQTT_NOT_AUTHENTICATED",
        "latest_report_fresh": "BAMBU_MQTT_REPORT_NOT_FRESH",
        "storage_transfer_path_verified": "BAMBU_STORAGE_TRANSFER_PATH_NOT_VERIFIED",
        "printer_safe_state_verified": "BAMBU_PRINTER_SAFE_STATE_NOT_VERIFIED",
        "start_command_draft_prepared": "BAMBU_START_COMMAND_DRAFT_NOT_PREPARED",
    }
    for key, code in required_check_codes.items():
        if key in checks and not bool(checks.get(key)):
            add(code)

    gate_checks = {
        "draft_valid": bool(draft.get("ok")),
        "operator_confirmed": bool(operator_confirmed),
        "guardian_approved": bool(guardian_approved),
        "dry_run": bool(dry_run),
        "device_screen_can_start_print": bool(actions.get("can_start_print", False)),
        "device_screen_can_prepare_start_command": bool(actions.get("can_prepare_start_command", False)),
        "preprint_gate_state": preprint_gate.get("state", ""),
        "preprint_gate_checks": checks,
    }
    return blockers, gate_checks


def _append_bambu_bed_clear_blocker(blockers: list[str], manager: PrinterDeviceBridgeManager) -> dict[str, object]:
    """Add the post-ejection bed-clear blocker to a start-like gate when required."""
    bed_clear = manager.bed_clear_status()
    bed_clear_blocker = str(bed_clear.get("blocking_code") or "")
    if bed_clear_blocker and bed_clear_blocker not in blockers:
        blockers.append(bed_clear_blocker)
    return bed_clear


def _bambu_autoejection_operator_checklist(req: PrinterStartGateRequest, remote_path: str) -> dict[str, object]:
    """Report operator-managed Bambu ejection context without blocking motion."""
    required = ".autoeject" in str(remote_path or "").lower()
    checklist = {
        "door_or_front_path_clear": True,
        "ejection_ramp_or_bin_ready": True,
        "toolhead_cover_secured": True,
        "release_surface_confirmed": True,
        "release_surface_profile": str(req.release_surface_profile or "operator-admin-managed").strip(),
        "first_ejection_supervised": True,
        "operator_managed": True,
    }
    return {
        "required": required,
        "ok": True,
        "blockers": [],
        **checklist,
    }


def _bambu_post_publish_status(observation: dict[str, object]) -> dict[str, object]:
    """Classify a fresh post-MQTT observation so publish ack is not mistaken for print start."""
    if not observation:
        return {
            "status": "timeout",
            "failure_code": "BAMBU_POST_PUBLISH_OBSERVATION_MISSING",
            "message": "No fresh printer observation was available after MQTT publish.",
        }
    if not bool(observation.get("ok")):
        return {
            "status": "failed",
            "failure_code": str(observation.get("failure_code") or "BAMBU_POST_PUBLISH_OBSERVATION_FAILED"),
            "message": str(observation.get("message") or observation.get("error") or "Post-publish observation failed."),
        }
    device_screen = observation.get("device_screen") if isinstance(observation.get("device_screen"), dict) else {}
    progress_panel = device_screen.get("progress_panel") if isinstance(device_screen.get("progress_panel"), dict) else {}
    preprint_gate = observation.get("preprint_gate") if isinstance(observation.get("preprint_gate"), dict) else {}
    state = str(
        progress_panel.get("gcode_state")
        or progress_panel.get("state")
        or preprint_gate.get("state")
        or ""
    ).strip()
    normalized = state.upper()
    running_states = {"RUNNING", "PRINTING", "PREPARE", "PREPARING", "HEATING", "SLICING"}
    idle_states = {"IDLE", "FINISH", "FINISHED", "READY", "UNKNOWN", "UPLOADED_NOT_STARTED", "HTTP_ARTIFACT_READY_NOT_STARTED"}
    failed_states = {"FAILED", "FAIL", "ERROR", "CANCELLED", "CANCELED", "ABORTED"}
    if normalized in running_states:
        job = device_screen.get("job") or {}
        return {"status": "running", "failure_code": "", "message": "Printer reported an active print/preparation state.",
                "task_id": str(observation.get("observed_job_id") or job.get("task_id") or "")}
    if normalized in failed_states:
        return {
            "status": "failed",
            "failure_code": "BAMBU_PROJECT_FILE_START_FAILED",
            "message": f"Printer reported a failed post-publish state: {state or 'unknown'}.",
        }
    if normalized in idle_states or not normalized:
        return {
            "status": "idle",
            "failure_code": "BAMBU_PROJECT_FILE_ACCEPTED_BUT_NOT_STARTED",
            "message": "MQTT project_file publish was acknowledged, but the fresh printer observation did not show RUNNING/PRINTING/PREPARE.",
        }
    return {
        "status": "timeout",
        "failure_code": "BAMBU_PROJECT_FILE_START_STATE_UNKNOWN",
        "message": f"Post-publish printer state was not classified as running: {state}.",
    }


def _bambu_direct_standalone_gcode(standalone_artifact: dict[str, object]) -> dict[str, object]:
    """Build a direct MQTT gcode_line payload from a standalone autoejection artifact."""
    path = Path(str(standalone_artifact.get("patched_artifact_path") or "")).expanduser()
    try:
        gcode_text = path.read_text(encoding="utf-8")
    except Exception as exc:
        return {
            "ok": False,
            "failure_code": "BAMBU_STANDALONE_GCODE_READ_FAILED",
            "message": str(exc),
            "source_path": str(path),
        }
    direct_lines: list[str] = []
    skipped_wait_commands: list[str] = []
    cooldown_threshold_c: float | None = None
    for raw_line in gcode_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        cooldown_match = re.search(r"^\s*M190\b.*\b[RS]\s*(-?\d+(?:\.\d+)?)", line, flags=re.IGNORECASE)
        if cooldown_match:
            skipped_wait_commands.append(line)
            try:
                cooldown_threshold_c = float(cooldown_match.group(1))
            except (TypeError, ValueError):
                cooldown_threshold_c = None
            continue
        direct_lines.append(line)
    if not direct_lines:
        return {
            "ok": False,
            "failure_code": "BAMBU_STANDALONE_GCODE_EMPTY",
            "source_path": str(path),
        }
    return {
        "ok": True,
        "schema": "bambu_direct_standalone_gcode.v1",
        "source_path": str(path),
        "line_count": len(direct_lines),
        "skipped_wait_commands": skipped_wait_commands,
        "cooldown_threshold_c": cooldown_threshold_c,
        "gcode": "\n".join(direct_lines).rstrip() + "\n",
    }


def _bambu_direct_bed_cooldown_status(
    *,
    direct_gcode: dict[str, object],
    prepare_result: dict[str, object],
    waited_sec: float = 0.0,
    attempts: int = 1,
) -> dict[str, object]:
    """Return whether direct standalone motion is allowed by current bed temperature."""
    threshold = direct_gcode.get("cooldown_threshold_c")
    if not isinstance(threshold, (int, float)):
        return {
            "ok": True,
            "status": "not_required",
            "bed_current_c": None,
            "cooldown_threshold_c": None,
            "waited_sec": float(waited_sec),
            "attempts": int(attempts),
        }
    device_screen = prepare_result.get("device_screen") if isinstance(prepare_result.get("device_screen"), dict) else {}
    thermal = device_screen.get("thermal") if isinstance(device_screen.get("thermal"), dict) else {}
    raw_bed = thermal.get("bed_current_c")
    try:
        bed_current = float(raw_bed)
    except (TypeError, ValueError):
        return {
            "ok": False,
            "status": "unknown",
            "failure_code": "BAMBU_BED_TEMPERATURE_UNKNOWN",
            "bed_current_c": raw_bed,
            "cooldown_threshold_c": float(threshold),
            "waited_sec": float(waited_sec),
            "attempts": int(attempts),
        }
    clear = bed_current <= float(threshold) + 0.5
    return {
        "ok": clear,
        "status": "clear" if clear else "cooldown_pending",
        "failure_code": "" if clear else "BAMBU_BED_COOLDOWN_PENDING",
        "bed_current_c": bed_current,
        "cooldown_threshold_c": float(threshold),
        "waited_sec": float(waited_sec),
        "attempts": int(attempts),
    }


def _bambu_direct_gcode_gate_blockers(
    *,
    direct_gcode: dict[str, object],
    prepare_result: dict[str, object],
    bed_cooldown: dict[str, object] | None = None,
    operator_confirmed: bool,
    guardian_approved: bool,
    dry_run: bool,
) -> tuple[list[str], dict[str, object]]:
    """Return publish blockers for direct MQTT gcode_line motion.

    Direct gcode_line motion does not need FTPS storage, a Bambu project_file
    draft, or the device-screen print-start action. It still requires fresh
    MQTT telemetry, a safe printer state, and explicit operator/Guardian gates.
    """
    device_screen = prepare_result.get("device_screen") if isinstance(prepare_result.get("device_screen"), dict) else {}
    connection = device_screen.get("connection") if isinstance(device_screen.get("connection"), dict) else {}
    preprint_gate = prepare_result.get("preprint_gate") if isinstance(prepare_result.get("preprint_gate"), dict) else {}
    checks = preprint_gate.get("checks") if isinstance(preprint_gate.get("checks"), dict) else {}
    blockers: list[str] = []

    def add(code: str) -> None:
        if code and code not in blockers:
            blockers.append(code)

    if not direct_gcode.get("ok"):
        add(str(direct_gcode.get("failure_code") or "BAMBU_DIRECT_GCODE_INVALID"))
    if dry_run:
        add("BAMBU_START_DRY_RUN")
    if not operator_confirmed:
        add("BAMBU_OPERATOR_CONFIRMATION_REQUIRED")
    if not guardian_approved:
        add("BAMBU_GUARDIAN_APPROVAL_REQUIRED")
    if connection.get("mqtt") not in {"connected", "virtual"}:
        add("BAMBU_MQTT_NOT_AUTHENTICATED")
    required_check_codes = {
        "mqtt_authenticated_or_virtual": "BAMBU_MQTT_NOT_AUTHENTICATED",
        "latest_report_fresh": "BAMBU_MQTT_REPORT_NOT_FRESH",
        "printer_safe_state_verified": "BAMBU_PRINTER_SAFE_STATE_NOT_VERIFIED",
    }
    for key, code in required_check_codes.items():
        if key in checks and not bool(checks.get(key)):
            add(code)
    if bed_cooldown is None:
        bed_cooldown = _bambu_direct_bed_cooldown_status(
            direct_gcode=direct_gcode,
            prepare_result=prepare_result,
        )
    if not bed_cooldown.get("ok"):
        add(str(bed_cooldown.get("failure_code") or "BAMBU_BED_COOLDOWN_PENDING"))
    return blockers, {
        "direct_gcode_valid": bool(direct_gcode.get("ok")),
        "operator_confirmed": bool(operator_confirmed),
        "guardian_approved": bool(guardian_approved),
        "dry_run": bool(dry_run),
        "mqtt": connection.get("mqtt", "unknown"),
        "preprint_gate_state": preprint_gate.get("state", ""),
        "preprint_gate_checks": checks,
        "bed_cooldown": bed_cooldown,
        "project_file_storage_ignored": True,
    }


def install_printer_start(app: FastAPI, services):
    def _bambu_autoejection_camera_gate(manager: PrinterDeviceBridgeManager, remote_path: str) -> dict[str, object]:
        """Require visible camera evidence before publishing an autoeject artifact."""
        if ".autoeject" not in str(remote_path or "").lower():
            return {}
        try:
            probe = manager.video_status({})
        except Exception as exc:
            probe = {
                "ok": False,
                "status": "blocked",
                "failure_code": "BAMBU_AUTOEJECTION_CAMERA_STATUS_FAILED",
                "message": str(exc),
                "video_status": {
                    "ok": False,
                    "status": "blocked",
                    "failure_code": "BAMBU_AUTOEJECTION_CAMERA_STATUS_FAILED",
                    "snapshot_url": "",
                    "blockers": ["BAMBU_AUTOEJECTION_CAMERA_STATUS_FAILED"],
                },
                "device_screen": {},
            }
        video_status = probe.get("video_status") if isinstance(probe.get("video_status"), dict) else {}
        device_screen = probe.get("device_screen") if isinstance(probe.get("device_screen"), dict) else {}
        camera_panel = device_screen.get("camera_panel") if isinstance(device_screen.get("camera_panel"), dict) else {}
        snapshot_url = str(video_status.get("snapshot_url") or camera_panel.get("snapshot_url") or "")
        frame_available = bool(probe.get("ok") and snapshot_url)
        snapshot_bytes = video_status.get("snapshot_bytes")
        if not isinstance(snapshot_bytes, (bytes, bytearray)) and frame_available:
            try:
                snapshot_bytes = services._capture_bambu_video_frame_bytes(manager)
            except Exception:
                snapshot_bytes = None
        camera_snapshot_path = ""
        if isinstance(snapshot_bytes, (bytes, bytearray)) and snapshot_bytes:
            evidence_dir = services.RUNTIME_PATHS.artifact_root / "bambu_camera_evidence"
            evidence_dir.mkdir(parents=True, exist_ok=True)
            evidence_path = evidence_dir / f"bambu-camera-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:8]}.jpg"
            evidence_path.write_bytes(bytes(snapshot_bytes))
            camera_snapshot_path = str(evidence_path)
        safe_video_status = {key: value for key, value in video_status.items() if key != "snapshot_bytes"}
        return {
            **safe_video_status,
            "camera_frame_available": frame_available,
            "snapshot_url": snapshot_url,
            "camera_snapshot_path": camera_snapshot_path or snapshot_url,
            "camera_snapshot_evidence_saved": bool(camera_snapshot_path),
            "blockers": [] if frame_available else ["BAMBU_AUTOEJECTION_CAMERA_FRAME_REQUIRED"],
            "device_screen": device_screen,
        }

    def _wait_for_bambu_direct_bed_cooldown(
        *,
        manager: PrinterDeviceBridgeManager,
        direct_gcode: dict[str, object],
        initial_prepare_result: dict[str, object],
        prepare_payload: dict[str, object],
    ) -> tuple[dict[str, object], dict[str, object]]:
        """Poll Bambu MQTT telemetry until direct standalone ejection is cool enough."""
        status = _bambu_direct_bed_cooldown_status(
            direct_gcode=direct_gcode,
            prepare_result=initial_prepare_result,
            waited_sec=0.0,
            attempts=1,
        )
        if status.get("ok") or status.get("status") == "not_required":
            return initial_prepare_result, status

        waited = 0.0
        attempts = 1
        max_wait = max(0.0, float(getattr(services, "_BAMBU_DIRECT_COOLDOWN_MAX_WAIT_SEC", services.BAMBU_DIRECT_COOLDOWN_MAX_WAIT_SEC)))
        poll = max(0.0, float(getattr(services, "_BAMBU_DIRECT_COOLDOWN_POLL_SEC", services.BAMBU_DIRECT_COOLDOWN_POLL_SEC)))
        latest_prepare = initial_prepare_result
        while waited < max_wait:
            sleep_for = min(poll, max_wait - waited)
            if sleep_for > 0:
                time.sleep(sleep_for)
                waited += sleep_for
            attempts += 1
            latest_prepare = manager.prepare(prepare_payload)
            status = _bambu_direct_bed_cooldown_status(
                direct_gcode=direct_gcode,
                prepare_result=latest_prepare,
                waited_sec=waited,
                attempts=attempts,
            )
            if status.get("ok"):
                return latest_prepare, status
            if status.get("status") == "unknown":
                return latest_prepare, status
            if poll <= 0 and waited >= max_wait:
                break
            if poll <= 0 and not status.get("ok"):
                # Test paths can set zero delay; still avoid a tight infinite loop.
                waited = max_wait
        return latest_prepare, {
            **status,
            "ok": False,
            "status": "timeout",
            "failure_code": "BAMBU_BED_COOLDOWN_TIMEOUT",
            "waited_sec": float(waited),
            "attempts": int(attempts),
        }

    @app.post("/api/printer/start-gate")
    async def post_printer_start_gate(req: PrinterStartGateRequest) -> dict[str, object]:
        """Evaluate the guarded Bambu start gate without publishing by default."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.bambu.start_gate",
                "provider": selected_profile.provider,
                "failure_code": "BAMBU_START_GATE_NOT_APPLICABLE",
                "message": "Start gate checks are only implemented for the Bambu Lab bridge.",
                "will_publish": False,
                "start_enabled": False,
                "ready_to_publish": False,
            }
        memory = BambuConnectionMemory(selected_profile.connection_memory_path)
        connection = memory.redacted()
        draft = services._priority_project_file_draft(manager, req,
            serial=str(connection.get("serial") or ""),
            remote_path=req.remote_path,
            subtask_name=req.subtask_name,
            plate_id=req.plate_id,
            use_ams=req.use_ams,
            ams_mapping=req.ams_mapping,
            timelapse=req.timelapse,
            bed_leveling=req.bed_leveling,
            flow_cali=req.flow_cali,
            vibration_cali=req.vibration_cali,
            layer_inspect=req.layer_inspect,
        )
        prepare_payload = {
            "runtime_mode": "live",
            **({"material": req.material} if req.material else {}),
            "health_only": False,
            "read_only_probe": True,
            "bambu_artifact_url": req.remote_path,
            "subtask_name": req.subtask_name,
            "plate_id": req.plate_id,
            "use_ams": req.use_ams,
            "ams_mapping": req.ams_mapping,
            "timelapse": req.timelapse,
            "bed_leveling": req.bed_leveling,
            "flow_cali": req.flow_cali,
            "vibration_cali": req.vibration_cali,
            "layer_inspect": req.layer_inspect,
        }
        prepare_result = manager.prepare(prepare_payload)
        blockers, gate_checks = _bambu_start_gate_blockers(
            draft=draft,
            prepare_result=prepare_result,
            operator_confirmed=req.operator_confirmed,
            guardian_approved=req.guardian_approved,
            dry_run=req.dry_run,
        )
        camera_status = services._bambu_autoejection_camera_gate(manager, req.remote_path)
        for code in camera_status.get("blockers", []) if isinstance(camera_status.get("blockers"), list) else []:
            if code and code not in blockers:
                blockers.append(str(code))
        autoejection_operator_checklist = _bambu_autoejection_operator_checklist(req, req.remote_path)
        for code in (
            autoejection_operator_checklist.get("blockers", [])
            if isinstance(autoejection_operator_checklist.get("blockers"), list)
            else []
        ):
            if code and code not in blockers:
                blockers.append(str(code))
        bed_clear = _append_bambu_bed_clear_blocker(blockers, manager)
        ready_to_publish = not blockers
        return {
            "ok": True,
            "tool": "printer.bambu.start_gate",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection": connection,
            "draft": draft,
            "preprint_gate": prepare_result.get("preprint_gate", {}),
            "device_screen": prepare_result.get("device_screen", {}),
            "operator_actions": prepare_result.get("operator_actions", []),
            "checks": gate_checks,
            "camera_status": camera_status,
            "autoejection_operator_checklist": autoejection_operator_checklist,
            "bed_clear": bed_clear,
            "blockers": blockers,
            "ready_to_publish": ready_to_publish,
            "will_publish": False,
            "start_enabled": ready_to_publish,
            "message": (
                "Bambu start gate is ready, but this endpoint does not publish by itself."
                if ready_to_publish
                else "Bambu start gate blocked; no MQTT publish was attempted."
            ),
        }

    @app.post("/api/printer/start-publish")
    async def post_printer_start_publish(req: PrinterStartGateRequest) -> dict[str, object]:
        """Publish the Bambu project_file command only after every guarded start gate passes."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.bambu.start_publish",
                "provider": selected_profile.provider,
                "failure_code": "BAMBU_START_PUBLISH_NOT_APPLICABLE",
                "message": "Start publish is only implemented for the Bambu Lab bridge.",
                "will_publish": False,
                "published": False,
                "ready_to_publish": False,
            }
        memory = BambuConnectionMemory(selected_profile.connection_memory_path)
        raw_connection = memory.load()
        raw_auth = raw_connection.get("auth") if isinstance(raw_connection.get("auth"), dict) else {}
        connection = memory.redacted()
        draft = services._priority_project_file_draft(manager, req,
            serial=str(connection.get("serial") or ""),
            remote_path=req.remote_path,
            subtask_name=req.subtask_name,
            plate_id=req.plate_id,
            use_ams=req.use_ams,
            ams_mapping=req.ams_mapping,
            timelapse=req.timelapse,
            bed_leveling=req.bed_leveling,
            flow_cali=req.flow_cali,
            vibration_cali=req.vibration_cali,
            layer_inspect=req.layer_inspect,
        )
        prepare_payload = {
            "runtime_mode": "live",
            **({"material": req.material} if req.material else {}),
            "health_only": False,
            "read_only_probe": True,
            "bambu_artifact_url": req.remote_path,
            "subtask_name": req.subtask_name,
            "plate_id": req.plate_id,
            "use_ams": req.use_ams,
            "ams_mapping": req.ams_mapping,
            "timelapse": req.timelapse,
            "bed_leveling": req.bed_leveling,
            "flow_cali": req.flow_cali,
            "vibration_cali": req.vibration_cali,
            "layer_inspect": req.layer_inspect,
        }
        prepare_result = manager.prepare(prepare_payload)
        blockers, gate_checks = _bambu_start_gate_blockers(
            draft=draft,
            prepare_result=prepare_result,
            operator_confirmed=req.operator_confirmed,
            guardian_approved=req.guardian_approved,
            dry_run=req.dry_run,
        )
        camera_status = services._bambu_autoejection_camera_gate(manager, req.remote_path)
        for code in camera_status.get("blockers", []) if isinstance(camera_status.get("blockers"), list) else []:
            if code and code not in blockers:
                blockers.append(str(code))
        autoejection_operator_checklist = _bambu_autoejection_operator_checklist(req, req.remote_path)
        for code in (
            autoejection_operator_checklist.get("blockers", [])
            if isinstance(autoejection_operator_checklist.get("blockers"), list)
            else []
        ):
            if code and code not in blockers:
                blockers.append(str(code))
        bed_clear = _append_bambu_bed_clear_blocker(blockers, manager)
        ready_to_publish = not blockers
        base_payload: dict[str, object] = {
            "tool": "printer.bambu.start_publish",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection": connection,
            "draft": draft,
            "preprint_gate": prepare_result.get("preprint_gate", {}),
            "device_screen": prepare_result.get("device_screen", {}),
            "operator_actions": prepare_result.get("operator_actions", []),
            "checks": gate_checks,
            "camera_status": camera_status,
            "autoejection_operator_checklist": autoejection_operator_checklist,
            "blockers": blockers,
            "ready_to_publish": ready_to_publish,
        }
        if not ready_to_publish:
            return {
                **base_payload,
                "ok": False,
                "failure_code": "BAMBU_START_GATE_BLOCKED",
                "will_publish": False,
                "published": False,
                "start_enabled": False,
                "message": "Bambu start publish blocked by start-gate checks; no MQTT command was sent.",
            }

        manual = _reserve_manual_printer(manager, "publish")
        publish_result = manager.mqtt_client.publish_project_file_command(
            host=str(raw_connection.get("host") or ""),
            serial=str(connection.get("serial") or ""),
            username=str(connection.get("username") or "bblp"),
            access_code=str(raw_auth.get("access_code") or ""),
            topic=str(draft.get("topic") or ""),
            payload=draft.get("payload") if isinstance(draft.get("payload"), dict) else {},
            timeout_sec=manager.config.mqtt.publish_timeout_sec,
        )
        published = bool(publish_result.get("ok"))
        post_publish_observation: dict[str, object] = {}
        if published:
            try:
                post_publish_observation = manager.prepare({**prepare_payload, "post_publish_observation": True})
            except Exception as exc:
                post_publish_observation = {
                    "ok": False,
                    "failure_code": "BAMBU_POST_PUBLISH_OBSERVATION_FAILED",
                    "message": str(exc),
                }
        post_publish_state = _bambu_post_publish_status(post_publish_observation) if published else {
            "status": "failed",
            "failure_code": str(publish_result.get("failure_code") or "BAMBU_MQTT_PUBLISH_FAILED"),
            "message": "MQTT publish failed before post-publish observation.",
        }
        _record_manual_printer(manager, manual, post_publish_state.get("task_id"))
        post_publish_failure_code = str(post_publish_state.get("failure_code") or "")
        start_observed = bool(published and post_publish_state.get("status") == "running")
        if published and ".autoeject" in str(req.remote_path or ""):
            publish_evidence = services._bambu_bed_clear_publish_evidence(
                remote_path=req.remote_path,
                subtask_name=req.subtask_name,
                publish_result=publish_result,
                post_publish_state=post_publish_state,
            )
            bed_clear = manager.save_bed_clear_evidence(
                {
                    "bed_clear_required": True,
                    "bed_clear_verified": False,
                    "verification_method": "pending_post_print_verification",
                    "camera_snapshot_path": str(camera_status.get("camera_snapshot_path") or camera_status.get("snapshot_url") or ""),
                    **publish_evidence,
                }
            )
        effective_ok = bool(published and not post_publish_failure_code)
        return {
            **base_payload,
            "ok": effective_ok,
            "failure_code": "" if effective_ok else post_publish_failure_code,
            "will_publish": published,
            "published": published,
            "start_enabled": effective_ok,
            "publish_result": publish_result,
            "post_publish_observation": post_publish_observation,
            "post_publish_state": post_publish_state,
            "post_publish_status": str(post_publish_state.get("status") or ""),
            "post_publish_failure_code": post_publish_failure_code,
            "bed_clear": bed_clear,
            "message": (
                "Bambu MQTT project_file command was published and active start was observed."
                if effective_ok
                else str(post_publish_state.get("message") or "Bambu start publish did not reach an observed running state.")
            ),
        }

    return (
        _bambu_autoejection_camera_gate,
        post_printer_start_gate,
    )
