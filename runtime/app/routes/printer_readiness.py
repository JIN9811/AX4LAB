"""Printer readiness: AX4LAB web interface."""

from __future__ import annotations

import json
from pathlib import Path
from fastapi import FastAPI
from device_bridges.bambu_bridge import BambuConnectionMemory
from device_bridges.printer_fleet.instances import LAN
from utils.manipulation_profile import normalize_manipulation_agent_profile
from app.printer_requests import PrinterSpcReadinessRequest
from app.routes.printer_start import _append_bambu_bed_clear_blocker, _bambu_start_gate_blockers


def _readiness_section(
    *,
    section_id: str,
    label: str,
    status: str,
    detail: str,
    blockers: list[str] | None = None,
) -> dict[str, object]:
    """Return a compact operator-facing readiness section."""
    return {
        "id": section_id,
        "label": label,
        "status": status,
        "detail": detail,
        "blockers": blockers or [],
    }


def _spc_action_for_code(code: str, *, source: str = "gate") -> dict[str, object]:
    """Map backend gate codes into operator-facing actions without inventing status."""
    labels = {
        "BAMBU_FTPS_WRITE_FAILED": (
            "Fix Bambu transfer path",
            "FTPS read works but marker write failed. Confirm LAN/Developer mode, writable storage, or use a verified HTTP artifact route.",
        ),
        "BAMBU_FTPS_TOO_MANY_CONNECTIONS": (
            "Close stale Bambu FTPS sessions",
            "The printer reports too many FTPS connections. Close Bambu Studio/FTP clients or wait for stale sessions to expire, then retry.",
        ),
        "BAMBU_STORAGE_TRANSFER_PATH_NOT_VERIFIED": (
            "Verify sliced-artifact transfer",
            "Run Upload Path Probe or Prepare HTTP Artifact, then rerun SPC Readiness.",
        ),
        "BAMBU_START_DRY_RUN": (
            "Keep dry-run until final approval",
            "Dry-run blocks MQTT publish by design. Disable it only for the final explicit start command.",
        ),
        "BAMBU_OPERATOR_CONFIRMATION_REQUIRED": (
            "Confirm operator start",
            "The operator must explicitly confirm that the Bambu job may be started.",
        ),
        "BAMBU_GUARDIAN_APPROVAL_REQUIRED": (
            "Wait for Guardian approval",
            "Guardian must approve the artifact, printer state, and safety gate before publish.",
        ),
        "BAMBU_DEVICE_SCREEN_START_DISABLED": (
            "Wait for printer start-ready state",
            "The live device screen does not currently report that start is allowed.",
        ),
        "BAMBU_DEVELOPER_MODE_NOT_CONFIRMED": (
            "Confirm Developer Mode",
            "Save the Bambu connection setting after confirming the printer allows local write/control.",
        ),
        "BAMBU_LAN_MODE_NOT_CONFIRMED": (
            "Confirm LAN-only mode",
            "Save the Bambu connection setting after confirming local LAN control is enabled.",
        ),
        "BAMBU_AUTOEJECTION_NOT_REQUESTED": (
            "Configure autoejection provider",
            "Autonomous loop readiness needs a verified provider routine and pre/post eject vision evidence.",
        ),
        "BAMBU_POST_EJECT_BED_NOT_CLEAR": (
            "Verify Bambu bed-clear",
            "A previous autoejection run still requires bed-clear evidence. Use camera/vision or Mark Bed Clear before starting the next job.",
        ),
    }
    label, detail = labels.get(code, ("Review printer gate", "Inspect the corresponding backend gate evidence before proceeding."))
    return {
        "code": code,
        "label": label,
        "detail": detail,
        "severity": "blocking" if "REQUIRED" in code or "FAILED" in code or "DISABLED" in code else "warning",
        "source": source,
    }


def _spc_next_actions(
    *,
    blockers: list[str],
    operator_actions: list[object],
    autoejection_blockers: list[str],
) -> list[dict[str, object]]:
    """Build a de-duplicated operator action list from actual backend evidence."""
    ordered_codes: list[tuple[str, str]] = []
    for code in blockers:
        ordered_codes.append((str(code), "start_gate"))
    for item in operator_actions:
        if isinstance(item, dict) and item.get("code"):
            ordered_codes.append((str(item.get("code")), "operator_action"))
    for code in autoejection_blockers:
        ordered_codes.append((str(code), "autoejection_gate"))
    seen: set[str] = set()
    actions: list[dict[str, object]] = []
    for code, source in ordered_codes:
        if not code or code in seen:
            continue
        seen.add(code)
        actions.append(_spc_action_for_code(code, source=source))
    return actions[:8]


def _spc_readiness_level(
    *,
    level_id: str,
    label: str,
    status: str,
    detail: str,
    blocking_codes: list[str] | None = None,
    evidence: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return one operator-facing readiness level derived from backend gates."""
    return {
        "id": level_id,
        "label": label,
        "status": status,
        "detail": detail,
        "blocking_codes": blocking_codes or [],
        "evidence": evidence or {},
    }


def _looks_like_local_policy_ref(policy_ref: str) -> bool:
    """Return whether a policy reference should be proven on local disk."""
    text = str(policy_ref or "").strip()
    if not text or text.startswith("fake://"):
        return False
    return text.startswith(("/", "./", "../", "~", "outputs/", "artifacts/", "runs/"))


def _bambu_native_gcode_consumer_readiness() -> dict[str, object]:
    """Report that native Bambu G-code patch ejection does not need a robot consumer."""
    return {
        "schema": "bambu_autoejection_consumer_readiness.v1",
        "ready": True,
        "mode": "native_gcode_patch",
        "profile_saved": False,
        "profile_path": "",
        "profile_id": "bambu_gcode_patch",
        "strategy": "deterministic_gcode_patch",
        "task_id": "post_print_bed_clear",
        "skill_id": "bambu_native_autoejection",
        "source_location": "bambu_build_plate",
        "target_location": "front_clearance_zone",
        "policy_type": "none",
        "policy_backend": "printer_gcode",
        "policy_ref": "",
        "policy_local_path": "",
        "blockers": [],
    }


def install_printer_readiness(app: FastAPI, services):
    def _bambu_manipulation_consumer_readiness(*, mode: str = "live") -> dict[str, object]:
        """Verify that Bambu autoejection has an actual Manipulation Agent consumer path."""
        profile_path = (services.RUNTIME_PATHS.memory_root / "manipulation_agent_bridge.json")
        profile_saved = profile_path.exists()
        raw: dict[str, object] = {}
        if profile_saved:
            try:
                loaded = json.loads(profile_path.read_text(encoding="utf-8"))
                raw = loaded if isinstance(loaded, dict) else {}
            except Exception:
                raw = {}
        profile = normalize_manipulation_agent_profile(raw)
        strategy = str(profile.get("manipulation_strategy") or "")
        task_id = str(profile.get("task_id") or profile.get("skill_id") or "")
        profile_id = str(profile.get("profile_id") or "")
        policy_path = str(profile.get("policy_path") or "")
        policy_checkpoint_path = str(profile.get("policy_checkpoint_path") or "")
        policy_repo_id = str(profile.get("policy_repo_id") or "")
        policy_ref = policy_path or policy_checkpoint_path or policy_repo_id
        blockers: list[str] = []
        if not profile_saved:
            blockers.append("MANIPULATION_AGENT_DEFAULTS_NOT_SAVED")
        if strategy not in {"pi05_lerobot_policy", "lerobot_policy"}:
            blockers.append("MANIPULATION_AGENT_STRATEGY_NOT_ROLLOUT")
        if task_id != "transfer_to_utm":
            blockers.append("MANIPULATION_AGENT_TASK_NOT_3DP_TO_UTM")
        if not profile_id:
            blockers.append("MANIPULATION_AGENT_PROFILE_ID_REQUIRED")
        if not policy_ref:
            blockers.append("MANIPULATION_POLICY_REFERENCE_REQUIRED")
        if policy_ref.startswith("fake://") and str(mode).lower() == "live":
            blockers.append("MANIPULATION_FAKE_POLICY_NOT_ALLOWED_IN_LIVE")
        policy_local_path = ""
        if _looks_like_local_policy_ref(policy_ref):
            local_path = Path(policy_ref).expanduser()
            if not local_path.is_absolute():
                local_path = services.resolve_path(str(local_path))
            policy_local_path = str(local_path)
            if not local_path.exists():
                blockers.append("MANIPULATION_POLICY_LOCAL_PATH_NOT_FOUND")
        ready = not blockers
        return {
            "schema": "bambu_autoejection_consumer_readiness.v1",
            "ready": ready,
            "mode": str(mode or "live"),
            "profile_saved": profile_saved,
            "profile_path": str(profile_path),
            "profile_id": profile_id,
            "strategy": strategy,
            "task_id": task_id,
            "skill_id": str(profile.get("skill_id") or ""),
            "source_location": str(profile.get("source_location") or ""),
            "target_location": str(profile.get("target_location") or ""),
            "policy_type": str(profile.get("policy_type") or ""),
            "policy_backend": str(profile.get("policy_backend") or ""),
            "policy_ref": policy_ref,
            "policy_local_path": policy_local_path,
            "blockers": blockers,
        }

    def _bambu_autoejection_handoff_payload(
        autoejection: dict[str, object],
        *,
        position: str = "post_print",
        object_size_mm: list[float] | None = None,
        mode: str = "live",
        consumer_readiness: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Build the safe Bambu autoejection provider handoff packet without starting motion."""
        if not autoejection.get("can_run_test"):
            return {}
        consumer = consumer_readiness or _bambu_manipulation_consumer_readiness(mode=mode)
        if not consumer.get("ready"):
            return {}
        return {
            "schema": "bambu_autoejection_provider_handoff.v1",
            "status": "provider_handoff_ready",
            "provider": str(autoejection.get("provider") or "none"),
            "routine_id": str(autoejection.get("verified_routine_id") or ""),
            "pre_eject_vision_profile": str(autoejection.get("pre_eject_vision_profile") or ""),
            "post_eject_vision_profile": str(autoejection.get("post_eject_vision_profile") or ""),
            "position": position,
            "object_size_mm": [float(item) for item in object_size_mm] if object_size_mm else [],
            "mode": mode,
            "next_owner": "ManipulationAgent",
            "recommended_consumer_agent": "ManipulationAgent",
            "next_tool": "lerobot.manipulation-agent.run",
            "requires_provider_executor": True,
            "requires_guardian_approval": True,
            "requires_operator_confirmation": True,
            "motion_started": False,
            "dry_run_only": True,
            "consumer_readiness": consumer,
            "consumer_profile_id": str(consumer.get("profile_id") or ""),
            "consumer_policy_ref": str(consumer.get("policy_ref") or ""),
        }

    @app.post("/api/printer/spc-readiness")
    async def post_printer_spc_readiness(req: PrinterSpcReadinessRequest) -> dict[str, object]:
        """Aggregate real printer gates for the Specimen Making Agent without publishing."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.spc_readiness",
                "provider": selected_profile.provider,
                "failure_code": "SPC_READINESS_NOT_APPLICABLE",
                "message": "SPC readiness aggregation is currently implemented for the Bambu Lab device bridge.",
                "ready_for_live_print": False,
                "autonomous_cycle_ready": False,
                "will_publish": False,
                "sections": [],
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
        prepare_result = manager.prepare(
            {
                "runtime_mode": req.mode,
                "health_only": False,
                "read_only_probe": True,
                **({"material": req.material} if req.material else {}),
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
        )
        blockers, gate_checks = _bambu_start_gate_blockers(
            draft=draft,
            prepare_result=prepare_result,
            operator_confirmed=req.operator_confirmed,
            guardian_approved=req.guardian_approved,
            dry_run=req.dry_run,
        )
        bed_clear = _append_bambu_bed_clear_blocker(blockers, manager)
        bed_clear_blocker = str(bed_clear.get("blocking_code") or "")
        device_screen = prepare_result.get("device_screen") if isinstance(prepare_result.get("device_screen"), dict) else {}
        device_connection = device_screen.get("connection") if isinstance(device_screen.get("connection"), dict) else {}
        preprint_gate = prepare_result.get("preprint_gate") if isinstance(prepare_result.get("preprint_gate"), dict) else {}
        raw_preprint_blockers = preprint_gate.get("blockers", [])
        preprint_blockers = [str(item) for item in raw_preprint_blockers] if isinstance(raw_preprint_blockers, list) else []
        autoejection = manager.autoejection_status()
        raw_autoejection_blockers = autoejection.get("blockers", [])
        autoejection_blockers = [str(item) for item in raw_autoejection_blockers] if isinstance(raw_autoejection_blockers, list) else []
        connection_ready = bool(connection.get("host")) and bool(connection.get("serial")) and bool(connection.get("access_code_set"))
        mqtt_ready = device_connection.get("mqtt") in {"connected", "virtual"}
        transfer_ready = device_connection.get("transfer") in {"connected", "virtual"}
        ready_for_live_print = not blockers
        approval_blockers = [
            code
            for code in blockers
            if code in {"BAMBU_START_DRY_RUN", "BAMBU_OPERATOR_CONFIRMATION_REQUIRED", "BAMBU_GUARDIAN_APPROVAL_REQUIRED"}
        ]
        technical_blockers = [code for code in blockers if code not in set(approval_blockers)]
        technical_ready_for_start = not technical_blockers
        approval_ready_for_start = not approval_blockers
        autoejection_ready = bool(autoejection.get("can_run_test", False))
        native_patch = bool(autoejection.get("native_gcode_patch"))
        consumer_readiness = (
            _bambu_native_gcode_consumer_readiness()
            if native_patch
            else _bambu_manipulation_consumer_readiness(mode=req.mode)
        )
        autoejection_handoff = (
            {}
            if native_patch
            else _bambu_autoejection_handoff_payload(
                autoejection,
                position="post_print",
                mode=req.mode,
                consumer_readiness=consumer_readiness,
            )
        )
        if autoejection_ready and not native_patch and not consumer_readiness.get("ready"):
            autoejection_blockers = [*autoejection_blockers, *[str(item) for item in consumer_readiness.get("blockers", [])]]
            autoejection_ready = False
            autoejection_handoff = {}
        autonomous_cycle_ready = ready_for_live_print and autoejection_ready
        status = "ready" if ready_for_live_print else "blocked"
        operator_actions = prepare_result.get("operator_actions", [])
        operator_actions_list = operator_actions if isinstance(operator_actions, list) else []
        next_actions = _spc_next_actions(
            blockers=blockers,
            operator_actions=operator_actions_list,
            autoejection_blockers=autoejection_blockers,
        )
        primary_blocker = blockers[0] if blockers else (autoejection_blockers[0] if autoejection_blockers else "")
        operator_summary = {
            "title": "Ready for explicit Bambu start" if ready_for_live_print else "Blocked before Bambu start",
            "severity": "ready" if ready_for_live_print else "blocked",
            "primary_blocker": primary_blocker,
            "print_gate": "ready" if ready_for_live_print else "blocked",
            "technical_gate": "ready" if technical_ready_for_start else "blocked",
            "approval_gate": "ready" if approval_ready_for_start else "waiting",
            "autonomous_loop": "ready" if autonomous_cycle_ready else "attention",
            "publish_policy": "no MQTT publish from SPC readiness",
        }
        evidence = {
            "device_connection": {
                "mqtt": device_connection.get("mqtt", "unknown"),
                "transfer": device_connection.get("transfer", "unknown"),
                "video": device_connection.get("video", "unknown"),
            },
            "job": device_screen.get("job", {}) if isinstance(device_screen.get("job"), dict) else {},
            "preprint_gate_state": preprint_gate.get("state", "unknown"),
            "autoejection_status": autoejection.get("status", "unknown"),
            "autoejection_handoff": autoejection_handoff,
            "autoejection_consumer_readiness": consumer_readiness,
            "bed_clear": bed_clear,
        }
        preprint_checks = preprint_gate.get("checks") if isinstance(preprint_gate.get("checks"), dict) else {}
        transfer_blockers = [
            code
            for code in blockers
            if code
            in {
                "BAMBU_FTPS_WRITE_FAILED",
                "BAMBU_STORAGE_TRANSFER_PATH_NOT_VERIFIED",
                "BAMBU_START_COMMAND_DRAFT_NOT_PREPARED",
                "BAMBU_START_DRAFT_INVALID",
            }
        ]
        connection_blockers: list[str] = []
        if not connection_ready:
            connection_blockers.append("BAMBU_CONNECTION_MEMORY_INCOMPLETE")
        if not mqtt_ready:
            connection_blockers.append("BAMBU_MQTT_NOT_AUTHENTICATED")
        transfer_verified = bool(preprint_checks.get("storage_transfer_path_verified", False)) and transfer_ready
        readiness_levels = [
            _spc_readiness_level(
                level_id="connection",
                label="Printer connection",
                status="ready" if connection_ready and mqtt_ready else "blocked",
                detail=f"mqtt={device_connection.get('mqtt', 'unknown')} · host={connection.get('host') or 'missing'}",
                blocking_codes=connection_blockers,
                evidence={
                    "host": connection.get("host", ""),
                    "serial": connection.get("serial", ""),
                    "mqtt": device_connection.get("mqtt", "unknown"),
                    "access_code_set": bool(connection.get("access_code_set")),
                },
            ),
            _spc_readiness_level(
                level_id="transfer_path",
                label="Sliced artifact transfer",
                status="ready" if transfer_verified and not transfer_blockers else "blocked",
                detail=f"transfer={device_connection.get('transfer', 'unknown')} · storage_verified={bool(preprint_checks.get('storage_transfer_path_verified', False))}",
                blocking_codes=transfer_blockers,
                evidence={
                    "transfer": device_connection.get("transfer", "unknown"),
                    "preprint_gate_state": preprint_gate.get("state", "unknown"),
                    "storage_transfer_path_verified": bool(preprint_checks.get("storage_transfer_path_verified", False)),
                },
            ),
            _spc_readiness_level(
                level_id="start_approval",
                label="Operator / Guardian approval",
                status="ready" if approval_ready_for_start else "waiting",
                detail=(
                    f"operator={bool(req.operator_confirmed)} · guardian={bool(req.guardian_approved)}"
                    f" · dry_run={bool(req.dry_run)}"
                ),
                blocking_codes=approval_blockers,
                evidence={
                    "operator_confirmed": bool(req.operator_confirmed),
                    "guardian_approved": bool(req.guardian_approved),
                    "dry_run": bool(req.dry_run),
                },
            ),
            _spc_readiness_level(
                level_id="publish_command",
                label="MQTT publish command",
                status="ready" if ready_for_live_print else "blocked",
                detail="ready to publish from explicit Publish Start" if ready_for_live_print else "no MQTT command will be published",
                blocking_codes=blockers,
                evidence={
                    "draft_valid": bool(draft.get("ok")),
                    "device_screen_can_start_print": bool(gate_checks.get("device_screen_can_start_print")),
                    "will_publish_from_spc": False,
                },
            ),
            _spc_readiness_level(
                level_id="bed_clear",
                label="Post-ejection bed-clear",
                status="blocked" if bed_clear_blocker else "ready",
                detail=(
                    f"required={bool(bed_clear.get('bed_clear_required'))}"
                    f" · verified={bool(bed_clear.get('bed_clear_verified'))}"
                    f" · method={bed_clear.get('verification_method') or 'not recorded'}"
                ),
                blocking_codes=[bed_clear_blocker] if bed_clear_blocker else [],
                evidence=bed_clear,
            ),
            _spc_readiness_level(
                level_id="autoejection",
                label="Autoejection loop",
                status="ready" if autoejection_ready else "warning",
                detail=f"status={autoejection.get('status', 'unknown')} · provider={autoejection.get('provider') or 'none'}",
                blocking_codes=autoejection_blockers,
                evidence={
                    "can_run_test": bool(autoejection.get("can_run_test", False)),
                    "routine": autoejection.get("verified_routine_id", ""),
                    "pre_vision": autoejection.get("pre_eject_vision_profile", ""),
                    "post_vision": autoejection.get("post_eject_vision_profile", ""),
                    "handoff": autoejection_handoff,
                    "consumer_readiness": consumer_readiness,
                },
            ),
        ]

        sections = [
            _readiness_section(
                section_id="printer_connection",
                label="Printer connection",
                status="ready" if connection_ready else "blocked",
                detail=f"{connection.get('host') or 'host missing'} · {connection.get('serial') or 'serial missing'}",
                blockers=[] if connection_ready else ["BAMBU_CONNECTION_MEMORY_INCOMPLETE"],
            ),
            _readiness_section(
                section_id="device_screen",
                label="Live device screen",
                status="ready" if mqtt_ready and transfer_ready else "blocked",
                detail=f"mqtt={device_connection.get('mqtt', 'unknown')} · transfer={device_connection.get('transfer', 'unknown')}",
                blockers=[] if mqtt_ready and transfer_ready else ["BAMBU_DEVICE_SCREEN_NOT_READY"],
            ),
            _readiness_section(
                section_id="preprint_gate",
                label="Pre-print communication gate",
                status="ready" if not preprint_blockers else "blocked",
                detail=f"state={preprint_gate.get('state', 'unknown')}",
                blockers=preprint_blockers,
            ),
            _readiness_section(
                section_id="start_gate",
                label="MQTT start-command gate",
                status="ready" if ready_for_live_print else "blocked",
                detail="ready to publish after explicit run command" if ready_for_live_print else "publish blocked; no MQTT command sent",
                blockers=blockers,
            ),
            _readiness_section(
                section_id="bed_clear_gate",
                label="Post-ejection bed-clear",
                status="blocked" if bed_clear_blocker else "ready",
                detail=(
                    "bed clear verified"
                    if not bed_clear_blocker
                    else "previous autoejection requires bed-clear evidence"
                ),
                blockers=[bed_clear_blocker] if bed_clear_blocker else [],
            ),
            _readiness_section(
                section_id="autoejection_gate",
                label="Autoejection gate",
                status="ready" if autoejection_ready else "warning",
                detail=(
                    f"routine={autoejection.get('verified_routine_id') or 'not configured'}"
                    f" · provider={autoejection.get('provider') or 'none'}"
                ),
                blockers=autoejection_blockers,
            ),
        ]

        return {
            "ok": True,
            "tool": "printer.spc_readiness",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection": connection,
            "status": status,
            "technical_ready_for_start": technical_ready_for_start,
            "approval_ready_for_start": approval_ready_for_start,
            "ready_for_live_print": ready_for_live_print,
            "autonomous_cycle_ready": autonomous_cycle_ready,
            "will_publish": False,
            "start_enabled": ready_for_live_print,
            "draft": draft,
            "device_screen": device_screen,
            "preprint_gate": preprint_gate,
            "start_gate": {
                "checks": gate_checks,
                "blockers": blockers,
                "ready_to_publish": ready_for_live_print,
                "will_publish": False,
            },
            "autoejection": autoejection,
            "bed_clear": bed_clear,
            "autoejection_handoff": autoejection_handoff,
            "consumer_readiness": consumer_readiness,
            "operator_summary": operator_summary,
            "readiness_levels": readiness_levels,
            "next_actions": next_actions,
            "evidence": evidence,
            "sections": sections,
            "blockers": blockers,
            "operator_actions": operator_actions_list,
            "message": (
                "Specimen Making Agent can hand off to live print start after explicit operator run command."
                if ready_for_live_print
                else "Specimen Making Agent is waiting on printer readiness gates; no print command was published."
            ),
        }

    return (
        _bambu_manipulation_consumer_readiness,
        _bambu_autoejection_handoff_payload,
        post_printer_spc_readiness,
    )
