"""Utm readiness: AX4LAB web interface."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from device_bridges.windows_pyautogui_bridge import WindowsPyAutoGUIBridge
from utils.equipment_profiles import DEFAULT_UTM_PROFILE_ID


_DEFAULT_REQUIRED_UTM_LOCATORS = ("ready_state", "start_button", "running_state", "complete_state")


def _required_utm_locator_names(runtime_profile: dict[str, object]) -> list[str]:
    """Infer screen-control locator names required by the configured UTM protocol."""
    sequence = runtime_profile.get("sequence") if isinstance(runtime_profile.get("sequence"), list) else []
    names: list[str] = []
    for action in sequence:
        if not isinstance(action, dict):
            continue
        action_name = str(action.get("action") or "").strip()
        if action_name not in {"assert_visible", "wait_until", "click"}:
            continue
        target = str(action.get("target") or action.get("name") or "").strip()
        if target and target not in names:
            names.append(target)
    if not names:
        names = list(_DEFAULT_REQUIRED_UTM_LOCATORS)
    return names


def _configured_locator_names(locators: object) -> list[str]:
    if isinstance(locators, dict):
        return sorted(str(name) for name, value in locators.items() if isinstance(value, dict))
    return []


def _windows_utm_readiness_from_bridge(
    bridge: WindowsPyAutoGUIBridge,
    runtime_overrides: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return passive UTM readiness without touching live hardware endpoints."""
    overrides = runtime_overrides if isinstance(runtime_overrides, dict) else {}
    connection = bridge.connection_status()
    programs = bridge.list_programs({"runtime_mode": "test"})
    profile_status = bridge.utm_profile_status()
    profile = profile_status.get("profile") if isinstance(profile_status.get("profile"), dict) else {}
    program_id = str(overrides.get("program_id") or profile.get("program_id") or "utm_compression_start_v1")
    program_list = programs.get("programs") if isinstance(programs.get("programs"), list) else []
    program_ids = {str(item.get("program_id")) for item in program_list if isinstance(item, dict) and item.get("program_id")}
    runtime_profile: dict[str, object]
    runtime_payload_builder = getattr(bridge, "_runtime_program_payload", None)
    if callable(runtime_payload_builder):
        runtime_profile = runtime_payload_builder({"program_id": program_id, "runtime_mode": "live"})
    else:
        runtime_profile = dict(profile)
        runtime_profile.setdefault("program_id", program_id)
    for key, value in overrides.items():
        if key in {"sequence", "locators"}:
            if value:
                runtime_profile[key] = value
            continue
        if value not in (None, ""):
            runtime_profile[key] = value
    locators = runtime_profile.get("locators") if isinstance(runtime_profile.get("locators"), dict) else {}
    export_glob = str(runtime_profile.get("export_glob") or profile.get("export_glob") or "").strip()
    require_screen = bool(runtime_profile.get("require_screen_assertions", profile.get("require_screen_assertions", False)))
    simulate = bool(runtime_profile.get("simulate_utm_protocol", profile.get("simulate_utm_protocol", False)))
    required_locator_names = _required_utm_locator_names(runtime_profile)
    configured_locator_names = _configured_locator_names(locators)
    missing_required_locators = [name for name in required_locator_names if name not in set(configured_locator_names)]

    blockers: list[str] = []
    warnings: list[str] = []
    if not bool(connection.get("selected")):
        blockers.append("PYAUTOGUI_BRIDGE_NOT_SELECTED")
    if not bool(connection.get("token_configured")):
        blockers.append("PYAUTOGUI_TOKEN_MISSING")
    if program_id not in program_ids:
        blockers.append("UTM_PROGRAM_NOT_REGISTERED")
    if not export_glob:
        blockers.append("UTM_EXPORT_GLOB_MISSING")
    if require_screen and missing_required_locators:
        blockers.append("UTM_REQUIRED_LOCATORS_MISSING")
    if profile_status.get("source") != "memory":
        warnings.append("UTM_PROFILE_USING_REGISTERED_DEFAULTS")
    if not locators:
        warnings.append("UTM_LOCATORS_NOT_CAPTURED")
    elif missing_required_locators:
        warnings.append("UTM_LOCATOR_SET_INCOMPLETE")
    if not require_screen:
        warnings.append("UTM_SCREEN_ASSERTIONS_NOT_REQUIRED")
    if simulate:
        warnings.append("UTM_PROFILE_SIMULATION_ENABLED")

    status = "blocked" if blockers else "warning" if warnings else "ready"
    next_actions = [
        "Select a token-verified Windows bridge candidate." if "PYAUTOGUI_BRIDGE_NOT_SELECTED" in blockers else "",
        "Save the bridge token with the selected candidate." if "PYAUTOGUI_TOKEN_MISSING" in blockers else "",
        f"Register program {program_id}." if "UTM_PROGRAM_NOT_REGISTERED" in blockers else "",
        "Set the UTM export glob for the CSV file." if "UTM_EXPORT_GLOB_MISSING" in blockers else "",
        f"Capture required UTM locators: {', '.join(missing_required_locators)}." if "UTM_REQUIRED_LOCATORS_MISSING" in blockers else "",
        "Capture UTM screen locators and enable screen assertions before live autonomous UTM." if "UTM_LOCATORS_NOT_CAPTURED" in warnings or "UTM_SCREEN_ASSERTIONS_NOT_REQUIRED" in warnings else "",
        "Disable bench simulation before live UTM." if "UTM_PROFILE_SIMULATION_ENABLED" in warnings else "",
    ]
    return {
        "ok": not blockers,
        "tool": "equipment.pyautogui.utm_readiness",
        "status": status,
        "bridge": "windows_pyautogui",
        "program_id": program_id,
        "ready_for_setup_test": not blockers,
        "ready_for_autonomous_profile": not blockers and require_screen and bool(locators) and not missing_required_locators and not simulate,
        "runtime_overrides_applied": bool(overrides),
        "blockers": blockers,
        "warnings": warnings,
        "gates": {
            "connection_saved": bool(connection.get("selected")),
            "token_configured": bool(connection.get("token_configured")),
            "utm_program_registered": program_id in program_ids,
            "export_glob_configured": bool(export_glob),
            "locator_count": len(locators),
            "locator_names": configured_locator_names,
            "required_locator_names": required_locator_names,
            "missing_required_locators": missing_required_locators,
            "required_locators_complete": not missing_required_locators,
            "require_screen_assertions": require_screen,
            "simulate_utm_protocol": simulate,
            "profile_source": str(profile_status.get("source") or ""),
            "profile_memory_path": str(profile_status.get("profile_memory_path") or ""),
        },
        "next_actions": [item for item in next_actions if item],
    }


def _windows_bridge_request_log_from_bridge(
    bridge: WindowsPyAutoGUIBridge,
    *,
    runtime_mode: str = "live",
    confirm_live: bool = False,
) -> dict[str, object]:
    """Retrieve bridge request-audit events; live mode is non-actuating but explicit."""
    mode = "live" if str(runtime_mode).strip().lower() == "live" else "test"
    if mode == "live" and not confirm_live:
        return {
            "ok": False,
            "tool": "equipment.pyautogui.request_log",
            "status": "blocked",
            "bridge": "windows_pyautogui",
            "failure_code": "PYAUTOGUI_REQUEST_LOG_CONFIRMATION_REQUIRED",
            "message": "confirm_live=true is required before contacting the live Windows bridge request-log endpoint.",
            "events": [],
            "event_count": 0,
        }
    payload = {"runtime_mode": mode}
    if mode == "live":
        payload["force_live_bridge"] = True
    result = bridge.request_log(payload)
    events = result.get("events") if isinstance(result.get("events"), list) else []
    sanitized_events: list[dict[str, object]] = []
    for event in events[-100:]:
        if not isinstance(event, dict):
            continue
        sanitized_events.append(
            {
                key: value
                for key, value in event.items()
                if "token" not in str(key).lower() or str(key).lower() in {"token_auth_enabled", "token_header_present"}
            }
        )
    result["events"] = sanitized_events
    result["event_count"] = int(result.get("event_count") or len(sanitized_events))
    result.setdefault("request_log", result.get("request_log") or "")
    result.setdefault("non_actuating", True)
    return result


def bind_utm_readiness(services):
    def _windows_utm_proof_package_from_metadata(
        metadata: dict[str, object],
        *,
        run_id: str = "",
        passive_readiness: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Build a single operator/audit package for live Windows UTM proof review."""
        evidence_audit = services._windows_utm_evidence_audit_from_metadata(metadata, run_id=run_id)
        checklist = evidence_audit.get("proof_checklist") if isinstance(evidence_audit.get("proof_checklist"), list) else []
        required_items = [item for item in checklist if isinstance(item, dict) and item.get("required") is not False]
        missing_items = [item for item in required_items if item.get("ok") is not True]
        evidence_refs = [str(item) for item in evidence_audit.get("evidence_refs", []) if str(item or "").strip()] if isinstance(evidence_audit.get("evidence_refs"), list) else []
        screen_refs = [str(item) for item in evidence_audit.get("screen_evidence_refs", []) if str(item or "").strip()] if isinstance(evidence_audit.get("screen_evidence_refs"), list) else []
        data_refs = [str(item) for item in evidence_audit.get("data_evidence_refs", []) if str(item or "").strip()] if isinstance(evidence_audit.get("data_evidence_refs"), list) else []
        live_audit = evidence_audit.get("live_evidence_audit") if isinstance(evidence_audit.get("live_evidence_audit"), dict) else {}
        vision_evidence = live_audit.get("vision_evidence") if isinstance(live_audit.get("vision_evidence"), dict) else {}
        vision_frame_ids = [str(item) for item in vision_evidence.get("evidence_frame_ids", []) if str(item or "").strip()] if isinstance(vision_evidence.get("evidence_frame_ids"), list) else []
        request_audit = evidence_audit.get("request_audit_log") if isinstance(evidence_audit.get("request_audit_log"), dict) else {}
        save_export = live_audit.get("save_export") if isinstance(live_audit.get("save_export"), dict) else {}
        data_acquisition = evidence_audit.get("data_acquisition") if isinstance(evidence_audit.get("data_acquisition"), dict) else {}
        blockers = [str(item) for item in evidence_audit.get("blockers", []) if str(item or "").strip()] if isinstance(evidence_audit.get("blockers"), list) else []
        warnings = [str(item) for item in evidence_audit.get("warnings", []) if str(item or "").strip()] if isinstance(evidence_audit.get("warnings"), list) else []
        proof_ready = bool(evidence_audit.get("proof_ready"))
        ready_for_analysis = proof_ready and str(evidence_audit.get("status") or "") == "ready_for_analysis"
        last_preflight = metadata.get("last_windows_live_preflight_result") if isinstance(metadata.get("last_windows_live_preflight_result"), dict) else {}
        last_result = metadata.get("last_windows_utm_protocol_result") if isinstance(metadata.get("last_windows_utm_protocol_result"), dict) else metadata.get("last_windows_equipment_run_result") if isinstance(metadata.get("last_windows_equipment_run_result"), dict) else {}
        last_live_validation = metadata.get("last_windows_utm_live_validation") if isinstance(metadata.get("last_windows_utm_live_validation"), dict) else {}
        last_physical_validation = metadata.get("last_windows_utm_physical_validation") if isinstance(metadata.get("last_windows_utm_physical_validation"), dict) else {}
        source_packets = {
            "equipment_report": metadata.get("equipment_report") if isinstance(metadata.get("equipment_report"), dict) else {},
            "utm_data_ready": metadata.get("utm_data_ready") if isinstance(metadata.get("utm_data_ready"), dict) else {},
            "equipment_handoff": metadata.get("equipment_handoff") if isinstance(metadata.get("equipment_handoff"), dict) else {},
            "last_windows_utm_live_validation": last_live_validation,
            "last_windows_utm_physical_validation": last_physical_validation,
        }
        physical_evidence = evidence_audit.get("physical_execution") if isinstance(evidence_audit.get("physical_execution"), dict) else {}
        physical_execution_ok = bool(physical_evidence.get("dispatch_ok") is True and physical_evidence.get("identity_ok") is True)
        physical_execution = {
            "ok": physical_execution_ok,
            "source": "last_windows_utm_physical_validation" if last_physical_validation else "missing",
            "requested_physical_execute": bool(last_physical_validation.get("requested_physical_execute")),
            "execute_sent": bool(last_physical_validation.get("execute_sent")),
            "non_actuating": bool(last_physical_validation.get("non_actuating", True)),
            "status": str(last_physical_validation.get("status") or ""),
            "run_id": str(last_physical_validation.get("run_id") or ""),
            "sequence_id": str(last_physical_validation.get("sequence_id") or ""),
            "specimen_id": str(last_physical_validation.get("specimen_id") or ""),
            "program_id": str(last_physical_validation.get("program_id") or ""),
            "dispatch_ok": bool(physical_evidence.get("dispatch_ok")),
            "identity_ok": bool(physical_evidence.get("identity_ok")),
            "expected_identity": physical_evidence.get("expected", {}),
            "observed_identity": physical_evidence.get("observed", {}),
            "missing_identity_fields": physical_evidence.get("missing_identity_fields", []),
            "mismatched_identity_fields": physical_evidence.get("mismatched_identity_fields", []),
        }
        if not physical_execution_ok and "UTM_PHYSICAL_LIVE_EXECUTE_REQUIRED" not in blockers:
            blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_REQUIRED")
        if physical_execution.get("missing_identity_fields") and "UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_REQUIRED" not in blockers:
            blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_REQUIRED")
        if physical_execution.get("mismatched_identity_fields") and "UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_MISMATCH" not in blockers:
            blockers.append("UTM_PHYSICAL_LIVE_EXECUTE_IDENTITY_MISMATCH")
        physical_item = {
            "id": "physical_live_execute",
            "label": "Physical live /execute dispatch",
            "ok": physical_execution_ok,
            "required": True,
            "detail": "requires Run Physical Validation with execute_sent=true, non_actuating=false, status=verified_complete, and matching run/sequence/specimen/program identity",
            "source": "proof_package_manifest",
        }
        checklist = [physical_item, *[item for item in checklist if not (isinstance(item, dict) and item.get("id") == "physical_live_execute")]]
        required_items = [item for item in checklist if isinstance(item, dict) and item.get("required") is not False]
        missing_items = [item for item in required_items if item.get("ok") is not True]
        proof_ready = bool(proof_ready and physical_execution_ok)
        ready_for_analysis = bool(ready_for_analysis and physical_execution_ok and not blockers)
        manifest = {
            "physical_execution": physical_execution,
            "request_log": {
                "path": str(request_audit.get("path") or request_audit.get("request_log") or ""),
                "event_count": int(request_audit.get("event_count") or 0),
                "execute_event_seen": bool(request_audit.get("execute_event_seen")),
                "execute_event_count": int(request_audit.get("execute_event_count") or 0),
                "last_execute_at": str(request_audit.get("last_execute_at") or ""),
                "execute_payload_event_count": int(request_audit.get("execute_payload_event_count") or 0),
                "execute_result_event_count": int(request_audit.get("execute_result_event_count") or 0),
                "execute_run_ids": request_audit.get("execute_run_ids", []),
                "execute_sequence_ids": request_audit.get("execute_sequence_ids", []),
                "execute_specimen_ids": request_audit.get("execute_specimen_ids", []),
                "execute_program_ids": request_audit.get("execute_program_ids", []),
                "execute_identity_required": bool(request_audit.get("execute_identity_required")),
                "execute_identity_present": bool(request_audit.get("execute_identity_present")),
                "execute_identity_match": bool(request_audit.get("execute_identity_match")),
                "execute_identity_detail": request_audit.get("execute_identity_detail", {}),
            },
            "screen_evidence_refs": screen_refs,
            "screen_evidence_count": len(screen_refs),
            "data_evidence_refs": data_refs,
            "data_evidence_count": len(data_refs),
            "evidence_refs": list(dict.fromkeys(evidence_refs + screen_refs + data_refs)),
            "linux_data_path": str(data_acquisition.get("linux_path") or data_acquisition.get("local_path") or ""),
            "data_status": str(data_acquisition.get("status") or ""),
            "row_count_probe": data_acquisition.get("row_count_probe"),
            "save_export": {
                "ok": bool(save_export.get("ok")),
                "save_method": str(save_export.get("save_method") or data_acquisition.get("save_method") or ""),
                "save_attempted_by_agent": bool(save_export.get("save_attempted_by_agent", data_acquisition.get("save_attempted_by_agent"))),
                "save_confirmation_screen_ok": bool(save_export.get("save_confirmation_screen_ok", data_acquisition.get("save_confirmation_screen_ok"))),
                "windows_path": str(save_export.get("windows_path") or data_acquisition.get("windows_path") or ""),
                "linux_path": str(save_export.get("linux_path") or data_acquisition.get("linux_path") or data_acquisition.get("local_path") or ""),
                "recognized_save_method": bool(save_export.get("recognized_save_method")),
            },
            "vision_frame_ids": vision_frame_ids,
            "vision_frame_count": len(vision_frame_ids),
        }
        next_actions = [str(item) for item in evidence_audit.get("next_actions", []) if str(item or "").strip()] if isinstance(evidence_audit.get("next_actions"), list) else []
        if missing_items:
            next_actions = [
                "Resolve missing proof checklist items before Analysis handoff: " + ", ".join(str(item.get("id") or item.get("label") or "proof") for item in missing_items),
                *next_actions,
            ]
        elif ready_for_analysis:
            next_actions = ["Proof package is ready for Analysis handoff review.", *next_actions]
        return {
            "ok": ready_for_analysis,
            "tool": "equipment.pyautogui.live_proof_package",
            "status": "ready_for_analysis" if ready_for_analysis else "incomplete",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "run_id": run_id,
            "bridge": "windows_pyautogui",
            "ready_for_analysis": ready_for_analysis,
            "proof_ready": proof_ready,
            "required_item_count": len(required_items),
            "missing_required_item_count": len(missing_items),
            "missing_required_items": [
                {
                    "id": str(item.get("id") or ""),
                    "label": str(item.get("label") or item.get("id") or ""),
                    "detail": str(item.get("detail") or ""),
                }
                for item in missing_items
            ],
            "proof_checklist": checklist,
            "evidence_audit": evidence_audit,
            "passive_readiness": passive_readiness or {},
            "last_live_preflight": last_preflight,
            "last_windows_utm_result": last_result,
            "last_windows_utm_live_validation": last_live_validation,
            "last_windows_utm_physical_validation": last_physical_validation,
            "source_packets": source_packets,
            "manifest": manifest,
            "blockers": blockers,
            "warnings": warnings,
            "next_actions": list(dict.fromkeys(next_actions)),
        }

    def _persist_windows_utm_proof_package(package: dict[str, object]) -> dict[str, object]:
        """Persist the Windows UTM proof package as a run-local JSON artifact."""
        run_id = str(package.get("run_id") or services.controller._state.run_id or "run").strip() or "run"
        storage_id = package.get("validation_id") or run_id
        safe_run_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", storage_id).strip("._-")[:96] or "run"
        profile_id = str(package.get("equipment_profile_id") or DEFAULT_UTM_PROFILE_ID)
        artifact_dir = (services.RUNTIME_PATHS.artifact_root / "equipment") / safe_run_id / "utm"
        if profile_id != DEFAULT_UTM_PROFILE_ID:
            artifact_dir = artifact_dir / re.sub(r"[^A-Za-z0-9_-]", "_", profile_id)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = artifact_dir / f"windows_utm_proof_package_{stamp}.json"
        artifact = {
            "kind": "windows_utm_proof_package",
            "content_type": "application/json",
            "filename": path.name,
            "path": str(path),
            "local_path": str(path),
            "run_id": run_id,
            "ready_for_analysis": bool(package.get("ready_for_analysis")),
            "proof_ready": bool(package.get("proof_ready")),
            "missing_required_item_count": int(package.get("missing_required_item_count") or 0),
        }
        package = dict(package)
        package["package_artifact"] = artifact
        manifest = package.get("manifest") if isinstance(package.get("manifest"), dict) else {}
        manifest = dict(manifest)
        manifest["proof_package_path"] = str(path)
        manifest["proof_package_filename"] = path.name
        package["manifest"] = manifest
        path.write_text(json.dumps(package, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        try:
            artifact["size_bytes"] = path.stat().st_size
        except OSError:
            artifact["size_bytes"] = 0
        package["package_artifact"] = artifact
        path.write_text(json.dumps(package, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        return package

    return (
        _windows_utm_proof_package_from_metadata,
        _persist_windows_utm_proof_package,
    )
