"""Utm preflight: AX4LAB web interface."""

from __future__ import annotations

import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import FastAPI, HTTPException
from app.routes.utm_vision import validation_report_path
from utils.equipment_profiles import DEFAULT_UTM_PROFILE_ID, EquipmentProfileStore, scoped_equipment_profile_id
from device_bridges.windows_pyautogui_bridge import WindowsPyAutoGUIBridge
from orchestrator.state import Stage
from app.equipment_requests import WindowsBridgeLivePreflightRequest, WindowsBridgeLiveValidationRequest
from app.routes.utm_readiness import (
    _windows_bridge_request_log_from_bridge,
    _windows_utm_readiness_from_bridge,
)


def _windows_utm_live_preflight_from_bridge(
    bridge: WindowsPyAutoGUIBridge,
    *,
    include_locators: bool = True,
    include_screenshot: bool = False,
    include_request_log: bool = True,
    runtime_overrides: dict[str, object] | None = None,
) -> dict[str, object]:
    """Actively verify live Windows UTM setup without executing UTM controls."""
    passive = _windows_utm_readiness_from_bridge(bridge, runtime_overrides=runtime_overrides)
    passive_gates = passive.get("gates") if isinstance(passive.get("gates"), dict) else {}
    program_id = str(passive.get("program_id") or "utm_compression_start_v1")
    require_screen = bool(passive_gates.get("require_screen_assertions"))
    blockers = [str(item) for item in passive.get("blockers", []) if item]
    warnings = [str(item) for item in passive.get("warnings", []) if item]
    checks: list[dict[str, object]] = []
    touched_endpoints: list[str] = []
    evidence_refs: list[str] = []

    def add_check(name: str, status: str, detail: str = "", *, code: str = "") -> None:
        item: dict[str, object] = {"name": name, "status": status}
        if detail:
            item["detail"] = detail
        if code:
            item["code"] = code
        checks.append(item)

    def add_blocker(code: str, name: str, detail: str = "") -> None:
        if code not in blockers:
            blockers.append(code)
        add_check(name, "blocked", detail or code, code=code)

    def add_warning(code: str, name: str, detail: str = "") -> None:
        if code not in warnings:
            warnings.append(code)
        add_check(name, "warning", detail or code, code=code)

    def locator_count(payload: object) -> int:
        if isinstance(payload, dict):
            locators = payload.get("locators")
            if isinstance(locators, dict):
                return len(locators)
            if isinstance(locators, list):
                return len(locators)
        return 0

    add_check(
        "passive_readiness",
        str(passive.get("status") or "unknown"),
        f"setup gates: {', '.join(blockers + warnings) if blockers or warnings else 'ready'}",
    )

    touched_endpoints.append("/health")
    health = bridge.health({"runtime_mode": "live", "force_live_bridge": True})
    if not bool(health.get("ok")):
        add_blocker("LIVE_BRIDGE_HEALTH_FAILED", "bridge_health", str(health.get("failure_code") or health.get("message") or "health failed"))
        programs: dict[str, object] = {}
        locators: dict[str, object] = {}
        screenshot: dict[str, object] = {}
        request_log: dict[str, object] = {}
    else:
        add_check("bridge_health", "ok", str(health.get("status") or "ready"))
        pyautogui = health.get("pyautogui") if isinstance(health.get("pyautogui"), dict) else {}
        if isinstance(pyautogui, dict) and pyautogui.get("available") is False:
            add_blocker("LIVE_PYAUTOGUI_UNAVAILABLE", "pyautogui_import", "Windows bridge reports PyAutoGUI unavailable.")
        elif isinstance(pyautogui, dict):
            add_check("pyautogui_import", "ok", "PyAutoGUI available")
        else:
            add_warning("LIVE_PYAUTOGUI_STATUS_UNKNOWN", "pyautogui_import", "Health response did not include PyAutoGUI status.")

        touched_endpoints.append("/programs")
        programs = bridge.list_programs({"runtime_mode": "live", "force_live_bridge": True})
        program_list = programs.get("programs") if isinstance(programs.get("programs"), list) else []
        live_program_ids = {
            str(item.get("program_id"))
            for item in program_list
            if isinstance(item, dict) and item.get("program_id")
        }
        if not bool(programs.get("ok")):
            add_blocker("LIVE_PROGRAM_REGISTRY_FAILED", "program_registry", str(programs.get("failure_code") or programs.get("message") or "program registry failed"))
        elif program_id not in live_program_ids:
            add_blocker("LIVE_UTM_PROGRAM_NOT_REGISTERED", "utm_program", f"{program_id} missing from live Windows /programs response")
        else:
            add_check("utm_program", "ok", f"{program_id} registered")

        locators = {}
        if include_locators:
            touched_endpoints.append("/locators")
            locators = bridge.list_locators({"runtime_mode": "live", "force_live_bridge": True})
            live_locator_count = locator_count(locators)
            profile_locator_count = int(passive_gates.get("locator_count") or 0)
            if not bool(locators.get("ok")):
                add_warning("LIVE_LOCATOR_LIST_FAILED", "locator_library", str(locators.get("failure_code") or locators.get("message") or "locator listing failed"))
            elif require_screen and live_locator_count == 0 and profile_locator_count == 0:
                add_blocker("LIVE_UTM_LOCATORS_NOT_AVAILABLE", "locator_library", "screen assertions are required but no locator profile/library is available")
            elif live_locator_count == 0:
                add_warning("LIVE_LOCATOR_LIBRARY_EMPTY", "locator_library", "Windows locator library returned no stored locator entries")
            else:
                add_check("locator_library", "ok", f"{live_locator_count} Windows-side locator(s) visible")

        request_log: dict[str, object] = {}
        if include_request_log:
            touched_endpoints.append("/request-log")
            request_log = _windows_bridge_request_log_from_bridge(bridge, runtime_mode="live", confirm_live=True)
            if bool(request_log.get("ok")):
                add_check("request_audit_log", "ok", f"events={request_log.get('event_count', 0)}")
            else:
                add_warning("LIVE_REQUEST_LOG_UNAVAILABLE", "request_audit_log", str(request_log.get("failure_code") or request_log.get("message") or "request log unavailable"))

        screenshot = {}
        if include_screenshot:
            touched_endpoints.append("/screenshot")
            screenshot = bridge.screenshot(
                {
                    "runtime_mode": "live",
                    "force_live_bridge": True,
                    "run_id": "live-preflight",
                    "checkpoint": "preflight",
                }
            )
            if not bool(screenshot.get("ok")):
                add_blocker("LIVE_SCREENSHOT_FAILED", "preflight_screenshot", str(screenshot.get("failure_code") or screenshot.get("message") or "screenshot failed"))
            else:
                add_check("preflight_screenshot", "ok", str(screenshot.get("artifact_path") or screenshot.get("path") or "captured"))
                for key in ("artifact_path", "path", "local_path"):
                    if screenshot.get(key):
                        evidence_refs.append(str(screenshot[key]))
                        break

    status = "blocked" if blockers else "warning" if warnings else "ready"
    return {
        "ok": not blockers,
        "tool": "equipment.pyautogui.live_preflight",
        "status": status,
        "bridge": "windows_pyautogui",
        "program_id": program_id,
        "non_actuating": True,
        "touched_endpoints": touched_endpoints,
        "passive_readiness": passive,
        "health": health,
        "programs": programs,
        "locators": locators,
        "screenshot": screenshot,
        "request_log": request_log,
        "request_audit_log": {
            "ok": bool(request_log.get("ok")) if isinstance(request_log, dict) else False,
            "path": str(request_log.get("request_log") or "") if isinstance(request_log, dict) else "",
            "event_count": int(request_log.get("event_count") or 0) if isinstance(request_log, dict) else 0,
        },
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "ready_for_setup_test": not blockers,
        "ready_for_autonomous_profile": not blockers and bool(passive.get("ready_for_autonomous_profile")),
        "evidence_refs": evidence_refs,
        "next_actions": passive.get("next_actions", []),
    }


def _validation_subject(state):
    spec = state.current_experiment_spec or {}
    return (state.run_id, state.experiment_id, spec.get("specimen_id"), spec.get("equipment_profile_id") or DEFAULT_UTM_PROFILE_ID)


def install_utm_preflight(app: FastAPI, services):
    def selected_profile():
        return scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()

    @app.get("/api/equipment/windows/live-validation/{validation_id}")
    async def get_windows_equipment_live_validation(validation_id: str):
        """Read one saved validation without selecting or changing an experiment."""
        root = services.RUNTIME_PATHS.artifact_root
        profile_id = selected_profile()
        try:
            path = validation_report_path(root, profile_id, validation_id)
            if path.resolve() != path.absolute():
                raise ValueError("Unexpected report path")
            report = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(report, dict) and report.get("validation_id") == validation_id
                    and report.get("equipment_profile_id") == profile_id):
                return report
        except (ValueError, OSError):
            pass
        raise HTTPException(404, "Unknown Windows validation for this profile")

    @app.post("/api/equipment/windows/live-preflight")
    async def post_windows_equipment_live_preflight(req: WindowsBridgeLivePreflightRequest) -> dict[str, object]:
        """Actively check live Windows UTM readiness without starting equipment motion."""
        if not req.confirm_preflight:
            raise HTTPException(status_code=400, detail="confirm_preflight=true is required for live Windows preflight")
        bridge = services._equipment_bridge()
        result = _windows_utm_live_preflight_from_bridge(
            bridge,
            include_locators=req.include_locators,
            include_screenshot=req.include_screenshot,
            include_request_log=req.include_request_log,
        )
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.live_preflight",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_live_preflight",
            node_event=True,
        )
        return result

    @app.post("/api/equipment/windows/live-validation")
    async def post_windows_equipment_live_validation(req: WindowsBridgeLiveValidationRequest) -> dict[str, object]:
        """Build live UTM validation reports, optionally sending /execute after explicit physical confirmation."""
        execute_requested = bool(req.confirm_live_execute)
        if execute_requested:
            if not req.confirm_physical_setup_safe:
                raise HTTPException(status_code=400, detail="confirm_physical_setup_safe=true is required before physical live UTM validation")
        elif not req.confirm_non_actuating:
            raise HTTPException(status_code=400, detail="confirm_non_actuating=true or confirm_live_execute=true is required for Windows UTM validation")
        from scripts.lab_equipment_live_utm_validation import evaluate_live_validation, gate

        state = services.controller._state
        subject = _validation_subject(state)
        profile_id = selected_profile()
        requested_run = req.run_id.strip()
        # An unnamed manual dispatch needs its own stable retry key. Its report
        # gets a separate ID so repeated validations cannot replace evidence.
        run_id = requested_run or "utm-manual-" + uuid5(NAMESPACE_URL, state.run_id).hex
        validation_id = "utm-validation-" + uuid4().hex
        current_run, _, bound_specimen, current_profile = subject
        matches = ({"run_id", "specimen_id"} <= req.model_fields_set
                   and requested_run and requested_run == current_run and profile_id == current_profile
                   and req.specimen_id.strip() and req.specimen_id.strip() == bound_specimen)
        bridge = services._equipment_bridge()
        sequence_id = str(req.sequence_id or run_id).strip() or run_id
        specimen_id = str(req.specimen_id or "specimen-live-validation").strip() or "specimen-live-validation"
        program_id = str(req.program_id or "utm_compression_start_v1").strip() or "utm_compression_start_v1"
        common = {"runtime_mode": "live", "force_live_bridge": True}
        payload: dict[str, object] = {
            **common,
            "confirm_setup_gui_execute": True,
            "run_id": run_id,
            "sequence_id": sequence_id,
            "specimen_id": specimen_id,
            "program_id": program_id,
            "command": req.command or "Run UTM compression protocol and export CSV",
            "require_screen_assertions": req.require_screen_assertions,
            "require_window_focus": req.require_window_focus,
            "manual_save_required_if_no_artifact": req.manual_save_required_if_no_artifact,
            "simulate_utm_protocol": False,
        }
        if req.export_glob.strip():
            payload["export_glob"] = req.export_glob.strip()
        if req.artifact_timeout_s is not None:
            payload["artifact_timeout_s"] = req.artifact_timeout_s
        if req.stable_for_sec is not None:
            payload["stable_for_sec"] = req.stable_for_sec
        if req.expected_export_path.strip():
            payload["expected_export_path"] = req.expected_export_path.strip()
        if req.target_window.strip():
            payload["target_window"] = req.target_window.strip()
        if req.target_window_regex.strip():
            payload["target_window_regex"] = req.target_window_regex.strip()
        if req.locators:
            payload["locators"] = req.locators
        if req.sequence:
            payload["sequence"] = req.sequence

        touched_endpoints = ["/request-log", "/health"]
        request_log_before = _windows_bridge_request_log_from_bridge(bridge, runtime_mode="live", confirm_live=True)
        health = bridge.health(common)
        if bool(health.get("ok")):
            touched_endpoints.append("/programs")
            programs = bridge.list_programs(common)
        else:
            programs = {
                "ok": False,
                "tool": "equipment.pyautogui.list_programs",
                "status": "skipped",
                "failure_code": "LIVE_BRIDGE_HEALTH_FAILED",
                "programs": [],
            }

        readiness: dict[str, object] = {}
        preflight: dict[str, object] = {}
        execution: dict[str, object] | None = None
        execute_sent = False
        extra_gates: list[dict[str, object]] = []
        if execute_requested:
            readiness = _windows_utm_readiness_from_bridge(bridge, runtime_overrides=payload)
            preflight = _windows_utm_live_preflight_from_bridge(
                bridge,
                include_locators=True,
                include_screenshot=False,
                include_request_log=True,
                runtime_overrides=payload,
            )
            for endpoint in preflight.get("touched_endpoints", []) if isinstance(preflight.get("touched_endpoints"), list) else []:
                if isinstance(endpoint, str) and endpoint not in touched_endpoints:
                    touched_endpoints.append(endpoint)
            readiness_ok = bool(readiness.get("ready_for_autonomous_profile"))
            preflight_ok = bool(preflight.get("ready_for_autonomous_profile"))
            extra_gates.extend(
                [
                    gate(
                        "pre_execution_readiness",
                        readiness_ok,
                        f"status={readiness.get('status', '-')}; blockers={', '.join(str(item) for item in readiness.get('blockers', []) if str(item or '').strip()) or '-'}",
                        evidence=readiness,
                    ),
                    gate(
                        "pre_execution_live_preflight",
                        preflight_ok,
                        f"status={preflight.get('status', '-')}; blockers={', '.join(str(item) for item in preflight.get('blockers', []) if str(item or '').strip()) or '-'}",
                        evidence={"ready_for_autonomous_profile": preflight.get("ready_for_autonomous_profile"), "checks": preflight.get("checks", [])},
                    ),
                    gate(
                        "physical_setup_confirmation",
                        bool(req.confirm_physical_setup_safe),
                        "operator confirmed physical UTM setup safe before /execute",
                        evidence={"confirm_physical_setup_safe": bool(req.confirm_physical_setup_safe)},
                    ),
                ]
            )
            if readiness_ok and preflight_ok:
                touched_endpoints.append("/execute")
                execution = services._manual_windows_run(bridge, payload)
                execute_sent = True
            else:
                execution = {
                    "ok": False,
                    "tool": "equipment.pyautogui.run",
                    "status": "blocked",
                    "failure_code": "UTM_PHYSICAL_VALIDATION_PREFLIGHT_BLOCKED",
                    "message": "Physical UTM validation did not send /execute because readiness or live preflight gates are incomplete.",
                    "bridge_not_called": True,
                    "non_actuating": True,
                    "run_id": run_id,
                    "sequence_id": sequence_id,
                    "specimen_id": specimen_id,
                    "program_id": program_id,
                    "readiness": readiness,
                    "preflight": preflight,
                    "step_trace": [
                        {"step": "READINESS_PRECHECK", "status": "ok" if readiness_ok else "blocked", "detail": str(readiness.get("status") or "unknown")},
                        {"step": "LIVE_PREFLIGHT", "status": "ok" if preflight_ok else "blocked", "detail": str(preflight.get("status") or "unknown")},
                    ],
                }

        touched_endpoints.append("/request-log")
        request_log_after = _windows_bridge_request_log_from_bridge(bridge, runtime_mode="live", confirm_live=True)
        vision_proof = req.vision_proof if isinstance(req.vision_proof, dict) else {}
        report = evaluate_live_validation(
            run_id=run_id,
            sequence_id=sequence_id,
            specimen_id=specimen_id,
            program_id=program_id,
            health=health,
            programs=programs,
            request_log_before=request_log_before,
            execution=execution,
            request_log_after=request_log_after,
            vision_proof=vision_proof,
            executed=execute_sent,
        )
        if extra_gates:
            report_gates = list(extra_gates) + [item for item in report.get("gates", []) if isinstance(item, dict)]
            blockers = [item for item in report_gates if item.get("required") and item.get("ok") is not True]
            summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
            summary = dict(summary)
            summary["required_gate_count"] = len([item for item in report_gates if item.get("required")])
            summary["passed_required_gate_count"] = len([item for item in report_gates if item.get("required") and item.get("ok") is True])
            summary["blocker_count"] = len(blockers)
            summary["physical_live_evidence_captured"] = execute_sent and not blockers
            report["gates"] = report_gates
            report["blockers"] = blockers
            report["summary"] = summary
            report["ok"] = not blockers
            if blockers:
                report["status"] = "blocked"
        report["tool"] = "equipment.pyautogui.live_validation"
        report["touched_endpoints"] = list(dict.fromkeys(touched_endpoints))
        report["request_audit_log"] = request_log_after
        report["requested_physical_execute"] = execute_requested
        report["execute_sent"] = execute_sent
        report["ready_for_physical_live_run"] = (not execute_requested) and bool(report.get("ok"))
        report["pre_execution_readiness"] = readiness
        report["pre_execution_preflight"] = preflight
        report["execution_payload_preview"] = {key: value for key, value in payload.items() if key not in {"locators", "sequence"}}
        if req.include_screenshot and not execute_sent:
            touched_endpoints.append("/screenshot")
            screenshot = bridge.screenshot(
                {
                    "runtime_mode": "live",
                    "force_live_bridge": True,
                    "run_id": run_id,
                    "checkpoint": "live_validation_pre_execute",
                }
            )
            evidence = report.get("evidence") if isinstance(report.get("evidence"), dict) else {}
            evidence = dict(evidence)
            evidence["non_actuating_screenshot"] = screenshot
            report["evidence"] = evidence
            report["screenshot"] = screenshot
            report["touched_endpoints"] = list(dict.fromkeys(touched_endpoints))
        report.update(validation_id=validation_id, equipment_profile_id=profile_id)
        report = services._persist_windows_utm_live_validation(report)
        runtime_promotion = (services._windows_utm_runtime_metadata_from_live_validation_report(report, run_id=run_id)
                             if execute_requested else {})
        # Recheck after dispatch, artifact I/O and audit. A later specimen must
        # never inherit even the fallback physical-validation report.
        def same_subject():
            return (services.controller._state is state and _validation_subject(state) == subject
                    and selected_profile() == profile_id)

        unchanged = same_subject()
        standalone = not (matches and unchanged)
        # A worker retry must reuse its dispatch identity. Evidence links must
        # identify exactly one observation even if two tabs retried that dispatch.
        evidence_id = validation_id if standalone else run_id
        workspace: dict[str, object] = {}
        if execute_requested:
            promotion_summary = {
                "run_id": run_id,
                "evidence_scope": "standalone" if standalone else "experiment",
                "evidence_id": evidence_id if unchanged else "",
                "verified": bool(runtime_promotion.get("verified")),
                "promoted_keys": [
                    key
                    for key in ("equipment_result", "equipment_report", "utm_data_ready", "equipment_handoff")
                    if isinstance(runtime_promotion.get(key), dict)
                ],
                "result_file": str(
                    runtime_promotion.get("equipment_result", {}).get("result_file", "")
                    if isinstance(runtime_promotion.get("equipment_result"), dict)
                    else ""
                ),
                "analysis_handoff_status": str(
                    runtime_promotion.get("equipment_handoff", {}).get("status", "")
                    if isinstance(runtime_promotion.get("equipment_handoff"), dict)
                    else ""
                ),
            }
            report["runtime_promotion"] = promotion_summary
            if runtime_promotion.get("verified") is True:
                for key in ("equipment_result", "equipment_report", "utm_data_ready", "equipment_handoff"):
                    value = runtime_promotion.get(key)
                    if isinstance(value, dict):
                        workspace[key] = value
                workspace["last_windows_utm_runtime_promotion"] = runtime_promotion
            report = services._persist_windows_utm_live_validation(report)
            workspace["last_windows_utm_physical_validation"] = report
        workspace["last_windows_utm_live_validation"] = report
        if not unchanged or not same_subject():
            if execute_requested and unchanged:
                promotion_summary.update(evidence_scope="standalone", evidence_id="")
                report = services._persist_windows_utm_live_validation(report)
            return report
        if standalone:
            if execute_requested:
                services._store_equipment_profile_evidence("last_windows_utm_standalone", {
                    "run_id": evidence_id, "source_run_id": run_id, "metadata": workspace,
                    "named_run_id": requested_run if requested_run != current_run else "",
                })
            return report
        for key, value in workspace.items():
            services._store_equipment_profile_evidence(key, value)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.live_validation",
            result=report,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_physical_live_validation" if execute_requested else "windows_utm_live_validation",
            node_event=True,
        )
        return report
