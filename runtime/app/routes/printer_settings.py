"""Printer settings: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import mimetypes
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from device_bridges.printer_fleet.instances import LAN
from orchestrator.state import Stage
from utils.printer_profile import save_print_profile
from utils.bambu_material_priority import MaterialPriority, load_priority, save_priority
from app.printer_requests import (
    PrinterProfileRequest,
    PrinterAutoejectionTestRequest,
    PrinterAutoejectionConfigRequest,
    PrinterBedClearRequest,
    PrinterBambuAutoejectionProofTemplateRequest,
    PrinterBambuAutoejectionCompletionAuditRequest,
)
from app.routes.printer_profiles import (
    _record_manual_printer,
    _reserve_manual_printer,
    _selected_printer_autoejection_payload,
    _selected_printer_profile_live_gates,
)
from app.routes.printer_start import _bed_observation, _bambu_autoejection_operator_checklist
from app.routes.printer_readiness import _bambu_native_gcode_consumer_readiness
from app.settings_fabrication import PRINTER_LOCK, register_printer


def install_printer_settings(app: FastAPI, services):
    def save_profile(manager, req):
        with PRINTER_LOCK:
            return save_print_profile(req.model_dump(), path=manager.profile_root() / "printer_profile.json")

    def save_finish(manager, req):
        payload = req.model_dump()
        legacy = payload.pop("fallback_to_robot_pickoff")
        if legacy is not None:
            payload["recovery_to_robot_pickoff"] = legacy
        with PRINTER_LOCK:
            return manager.save_autoejection_config(payload)

    @app.get("/printer-artifacts/bambu/{token}/{filename}")
    async def get_bambu_http_artifact(token: str, filename: str) -> FileResponse:
        """Serve a copied Bambu sliced artifact for printer-side HTTP fetch tests."""
        path = services._safe_bambu_http_export_path(token, filename)
        if not path.exists() or not path.is_file():
            raise HTTPException(status_code=404, detail="Bambu HTTP artifact not found")
        return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream", filename=path.name)

    @app.get("/api/printer/material-priority")
    async def get_printer_material_priority() -> dict[str, object]:
        manager = services._printer_bridge_manager()
        try:
            return {"ok": True, "priority": load_priority(path=(manager.profile_root() / "bambu_material_priority.json"))}
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=409, detail="BAMBU_MATERIAL_PRIORITY_INVALID") from exc

    @app.post("/api/printer/material-priority")
    async def post_printer_material_priority(req: MaterialPriority) -> dict[str, object]:
        manager = services._printer_bridge_manager()
        profile, _reason = manager.fleet_selection()
        if profile.protocol != LAN:
            raise HTTPException(status_code=400, detail="BAMBU_MATERIAL_PRIORITY_NOT_APPLICABLE")
        return {"ok": True, "priority": save_priority(req.model_dump(), path=(manager.profile_root() / "bambu_material_priority.json")), "will_publish": False}

    @app.get("/api/printer/profile")
    async def get_printer_profile() -> dict[str, object]:
        """Return operator-controlled 3DP print profile defaults."""
        manager = services._printer_bridge_manager()
        profile = services._selected_print_profile(manager)
        selected_profile, selection_reason = manager.fleet_selection()
        return {
            "ok": True,
            "profile": profile,
            "profile_path": str(manager.profile_root() / "printer_profile.json"),
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection_memory_path": str(selected_profile.connection_memory_path),
            "live_gates": _selected_printer_profile_live_gates(manager),
            "auto_ejection": _selected_printer_autoejection_payload(manager),
            "slicer": services._selected_printer_slicer_payload(manager),
        }

    @app.post("/api/printer/profile")
    async def post_printer_profile(req: PrinterProfileRequest) -> dict[str, object]:
        """Persist operator-controlled 3DP print profile defaults."""
        manager = services._printer_bridge_manager()
        save_profile(manager, req)
        profile = services._selected_print_profile(manager)
        selected_profile, selection_reason = manager.fleet_selection()
        return {
            "ok": True,
            "profile": profile,
            "profile_path": str(manager.profile_root() / "printer_profile.json"),
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection_memory_path": str(selected_profile.connection_memory_path),
            "live_gates": _selected_printer_profile_live_gates(manager),
            "auto_ejection": _selected_printer_autoejection_payload(manager),
            "slicer": services._selected_printer_slicer_payload(manager),
            "message": "3DP print profile saved for the active printer bridge.",
        }

    @app.get("/api/printer/autoejection-status")
    async def get_printer_autoejection_status() -> dict[str, object]:
        """Return selected-printer autoejection capability without running hardware motion."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        status = manager.autoejection_status()
        native_patch = bool(status.get("native_gcode_patch"))
        consumer_readiness = (
            _bambu_native_gcode_consumer_readiness()
            if native_patch
            else services._bambu_manipulation_consumer_readiness(mode="live")
        )
        blockers = [str(item) for item in status.get("blockers", [])] if isinstance(status.get("blockers"), list) else []
        if status.get("can_run_test") and not native_patch and not consumer_readiness.get("ready"):
            blockers = [*blockers, *[str(item) for item in consumer_readiness.get("blockers", [])]]
        return {
            "ok": True,
            "tool": "printer.autoejection_status",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "autoejection": status,
            "consumer_readiness": consumer_readiness,
            "can_run_test": bool(status.get("can_run_test", False) and (native_patch or consumer_readiness.get("ready"))),
            "blockers": blockers,
            "settings_path": str(manager.autoejection_memory().path),
            "message": (
                "The part stays on the bed."
                if status.get("retained_on_bed")
                else "Bambu Native G-code patch provider is configured and testable."
                if status.get("can_run_test") and native_patch
                else "Bambu autoejection routine and Manipulation Agent consumer are configured and testable."
                if status.get("can_run_test") and consumer_readiness.get("ready")
                else "Bambu autoejection provider is configured, but the Manipulation Agent consumer is not ready."
                if status.get("can_run_test")
                else "Bambu autoejection is blocked until a verified provider routine and vision evidence are configured."
            ),
        }

    @app.get("/api/printer/bed-clear")
    async def get_printer_bed_clear() -> dict[str, object]:
        """Return Bambu post-ejection bed-clear evidence without touching hardware."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        bed_clear = manager.bed_clear_status()
        return {
            "ok": True,
            "tool": "printer.bed_clear",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "bed_clear": bed_clear,
            "settings_path": str(manager.bed_clear_memory().path),
            "blockers": [bed_clear["blocking_code"]] if bed_clear.get("blocking_code") else [],
        }

    @app.post("/api/printer/bed-clear")
    async def post_printer_bed_clear(req: PrinterBedClearRequest) -> dict[str, object]:
        """Persist Bambu post-ejection bed-clear evidence from operator/camera/vision."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        from device_bridges.printer_fleet.dispatch import manual_clearance
        clearance = None
        if req.bed_clear_verified and req.verification_method == "operator":
            try:
                clearance = await asyncio.to_thread(manual_clearance, manager)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        bed_clear = manager.save_bed_clear_evidence(req.model_dump(exclude_unset=True))
        if clearance and bed_clear.get("bed_clear_verified"):
            store, action, evidence = clearance
            store.reconcile(action, evidence)
        return {
            "ok": True,
            "tool": "printer.bed_clear",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "bed_clear": bed_clear,
            "settings_path": str(manager.bed_clear_memory().path),
            "blockers": [bed_clear["blocking_code"]] if bed_clear.get("blocking_code") else [],
        }

    @app.post("/api/printer/bambu-autoejection-proof-template")
    async def post_printer_bambu_autoejection_proof_template(req: PrinterBambuAutoejectionProofTemplateRequest) -> dict[str, object]:
        """Write a fail-closed Bambu physical validation proof package scaffold."""
        from scripts.audit_bambu_autoejection_completion import write_proof_template

        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.bambu.improvement14_proof_template",
                "provider": selected_profile.provider,
                "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
                "status": "blocked",
                "failure_code": "BAMBU_PROOF_TEMPLATE_NOT_APPLICABLE",
                "message": "Bambu physical proof templates are only applicable to the selected Bambu Lab bridge.",
            }
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        default_path = services.RUNTIME_PATHS.artifact_root / "printer" / "manual" / "bambu" / f"bambu_autoejection_physical_validation_{stamp}.json"
        result = write_proof_template(
            req.proof_package_path or str(default_path),
            printer_profile_id=req.printer_profile_id or selected_profile.profile_id,
            provider=req.provider or "bambulab",
        )
        result = {
            **result,
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
        }
        await services.controller.emit_workspace_result(
            workspace="printer",
            tool="printer.bambu.improvement14_proof_template",
            result=result,
            stage=Stage.SPECIMEN,
            module_id="specimen",
            agent="specimen_agent",
            workflow="bambu_autoejection_proof_template",
            node_event=False,
        )
        return result

    @app.post("/api/printer/bambu-autoejection-completion-audit")
    async def post_printer_bambu_autoejection_completion_audit(req: PrinterBambuAutoejectionCompletionAuditRequest) -> dict[str, object]:
        """Audit Bambu physical autoejection proof evidence without running hardware."""
        from scripts.audit_bambu_autoejection_completion import audit as audit_bambu_autoejection_completion

        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.bambu.improvement14_completion_audit",
                "provider": selected_profile.provider,
                "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
                "status": "blocked",
                "failure_code": "BAMBU_COMPLETION_AUDIT_NOT_APPLICABLE",
                "message": "Bambu completion audit is only applicable to the selected Bambu Lab bridge.",
                "blockers": ["BAMBU_COMPLETION_AUDIT_NOT_APPLICABLE"],
            }
        result = audit_bambu_autoejection_completion(req.proof_package_path, latest=bool(req.latest))
        result = {
            **result,
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
        }
        await services.controller.emit_workspace_result(
            workspace="printer",
            tool="printer.bambu.improvement14_completion_audit",
            result=result,
            stage=Stage.SPECIMEN,
            module_id="specimen",
            agent="specimen_agent",
            workflow="bambu_autoejection_completion_audit",
            node_event=False,
        )
        return result

    @app.post("/api/printer/autoejection-config")
    async def post_printer_autoejection_config(req: PrinterAutoejectionConfigRequest) -> dict[str, object]:
        """Persist operator-verified Bambu autoejection settings without running motion."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.autoejection_config",
                "provider": selected_profile.provider,
                "failure_code": "BAMBU_AUTOEJECTION_CONFIG_NOT_APPLICABLE",
                "message": "Bambu autoejection config is only applicable to the Bambu Lab bridge.",
            }
        status = save_finish(manager, req)
        native_patch = bool(status.get("native_gcode_patch"))
        consumer_readiness = (
            _bambu_native_gcode_consumer_readiness()
            if native_patch
            else services._bambu_manipulation_consumer_readiness(mode="live")
        )
        blockers = [str(item) for item in status.get("blockers", [])] if isinstance(status.get("blockers"), list) else []
        if status.get("can_run_test") and not native_patch and not consumer_readiness.get("ready"):
            blockers = [*blockers, *[str(item) for item in consumer_readiness.get("blockers", [])]]
        return {
            "ok": True,
            "tool": "printer.autoejection_config",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "autoejection": status,
            "consumer_readiness": consumer_readiness,
            "can_run_test": bool(status.get("can_run_test", False) and (native_patch or consumer_readiness.get("ready"))),
            "blockers": blockers,
            "settings_path": str(manager.autoejection_memory().path),
            "message": (
                "Post-print setting saved. The part stays on the bed."
                if status.get("retained_on_bed")
                else "Bambu Native G-code patch config saved and testable."
                if status.get("can_run_test") and native_patch
                else "Bambu autoejection routine and Manipulation Agent consumer are configured and testable."
                if status.get("can_run_test") and consumer_readiness.get("ready")
                else "Bambu autoejection config saved, but the Manipulation Agent consumer is not ready."
                if status.get("can_run_test")
                else "Bambu autoejection config saved, but required routine or vision evidence is still missing."
            ),
        }

    @app.post("/api/printer/bambu-autoejection-sweep-test")
    async def post_printer_bambu_autoejection_sweep_test(req: PrinterAutoejectionTestRequest) -> dict[str, object]:
        """Generate a standalone Bambu full-bed sweep test artifact without publishing."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        autoejection = manager.autoejection_status() if selected_profile.protocol == LAN else {}
        sweep_artifact = manager.build_bambu_autoejection_sweep_test_artifact(
            specimen_id="bambu-sweep-test",
        )
        result = {
            "ok": bool(sweep_artifact.get("ok")),
            "tool": "printer.bambu.autoejection_sweep_test",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "status": "sweep_test_artifact_ready" if sweep_artifact.get("ok") else "blocked",
            "failure_code": "" if sweep_artifact.get("ok") else str(sweep_artifact.get("failure_code") or "BAMBU_AUTOEJECTION_SWEEP_TEST_FAILED"),
            "motion_started": False,
            "requested_start_immediately": bool(req.start_immediately),
            "autoejection": autoejection,
            "consumer_readiness": _bambu_native_gcode_consumer_readiness() if sweep_artifact.get("ok") else {},
            "standalone_artifact": sweep_artifact,
            "handoff": {},
            "autoejection_handoff": {},
            "message": "Bambu full-bed sweep test artifact is ready. No MQTT command was published.",
            "step_trace": [
                {"step": "AUTOEJECTION_GATE", "status": "ok" if sweep_artifact.get("ok") else "blocked", "detail": str(autoejection.get("provider") or sweep_artifact.get("failure_code") or "")},
                {
                    "step": "SWEEP_TEST_GCODE_ARTIFACT",
                    "status": "ready" if sweep_artifact.get("ok") else "blocked",
                    "detail": str(sweep_artifact.get("patched_artifact_path") or sweep_artifact.get("failure_code") or ""),
                },
            ],
        }
        await services.controller.emit_workspace_result(
            workspace="printer",
            tool="printer.bambu.autoejection_sweep_test",
            result=result,
            stage=Stage.SPECIMEN,
            module_id="specimen",
            agent="specimen_agent",
            workflow="autoejection_sweep_test",
        )
        return result

    @app.post("/api/printer/autoejection-test")
    async def post_printer_autoejection_test(req: PrinterAutoejectionTestRequest, request: Request) -> dict[str, object]:
        """Run a standalone autoejection test using the same ejection G-code builder."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        autoejection = manager.autoejection_status()
        if not autoejection.get("enabled"):
            result = {
                "ok": False,
                "tool": "printer.autoejection_test",
                "provider": "bambulab_x2d",
                "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
                "status": "blocked",
                "failure_code": "BAMBU_AUTOEJECTION_NOT_CONFIGURED",
                "message": "Bambu autoejection routine is not configured or verified yet.",
                "autoejection": autoejection,
                "step_trace": [{"step": "AUTOEJECTION_GATE", "status": "blocked", "detail": "not_configured"}],
            }
            await services.controller.emit_workspace_result(
                workspace="printer",
                tool="printer.autoejection_test",
                result=result,
                stage=Stage.SPECIMEN,
                module_id="specimen",
                agent="specimen_agent",
                workflow="autoejection_test",
            )
            return result
        if autoejection.get("native_gcode_patch"):
            consumer_readiness = _bambu_native_gcode_consumer_readiness()
            standalone_artifact = manager.build_standalone_bambu_autoejection_artifact(
                specimen_id=f"bambu-eject-{req.position}",
                position=req.position,
                object_size_mm=[float(item) for item in req.object_size_mm],
            )
            result = {
                "ok": bool(standalone_artifact.get("ok")),
                "tool": "printer.autoejection_test",
                "provider": "bambulab_x2d",
                "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
                "status": "standalone_artifact_ready" if standalone_artifact.get("ok") else "blocked",
                "failure_code": "" if standalone_artifact.get("ok") else str(standalone_artifact.get("failure_code") or "BAMBU_AUTOEJECTION_STANDALONE_FAILED"),
                "motion_started": False,
                "requested_start_immediately": bool(req.start_immediately),
                "autoejection": autoejection,
                "consumer_readiness": consumer_readiness,
                "standalone_artifact": standalone_artifact,
                "handoff": {},
                "autoejection_handoff": {},
                "message": "Bambu native G-code autoejection standalone artifact is ready. No MQTT command was published.",
                "step_trace": [
                    {"step": "AUTOEJECTION_GATE", "status": "ok", "detail": str(autoejection.get("provider") or "")},
                    {
                        "step": "STANDALONE_GCODE_ARTIFACT",
                        "status": "ready" if standalone_artifact.get("ok") else "blocked",
                        "detail": str(standalone_artifact.get("patched_artifact_path") or standalone_artifact.get("failure_code") or ""),
                    },
                ],
            }
            if (
                req.mode == "live"
                and req.start_immediately
                and standalone_artifact.get("ok")
            ):
                blockers: list[str] = []
                gate_checks = {
                    "operator_confirmed": bool(req.operator_confirmed),
                    "guardian_approved": bool(req.guardian_approved),
                    "dry_run": bool(req.dry_run),
                    "transport": "project_file",
                }
                if req.dry_run:
                    blockers.append("DRY_RUN_ENABLED")
                if not req.operator_confirmed:
                    blockers.append("OPERATOR_CONFIRMATION_REQUIRED")
                if not req.guardian_approved:
                    blockers.append("GUARDIAN_APPROVAL_REQUIRED")
                camera_status = services._bambu_autoejection_camera_gate(manager, ".autoeject.gcode")
                for code in camera_status.get("blockers", []) if isinstance(camera_status.get("blockers"), list) else []:
                    if code and code not in blockers:
                        blockers.append(str(code))
                autoejection_operator_checklist = _bambu_autoejection_operator_checklist(req, ".autoeject.gcode")
                for code in (
                    autoejection_operator_checklist.get("blockers", [])
                    if isinstance(autoejection_operator_checklist.get("blockers"), list)
                    else []
                ):
                    if code and code not in blockers:
                        blockers.append(str(code))
                bed_clear = _bed_observation(manager)
                if blockers:
                    result = {
                        **result,
                        "ok": False,
                        "status": "blocked",
                        "failure_code": "BAMBU_AUTOEJECTION_PROJECT_FILE_GATE_BLOCKED",
                        "blockers": blockers,
                        "gate_checks": gate_checks,
                        "camera_status": camera_status,
                        "autoejection_operator_checklist": autoejection_operator_checklist,
                        "bed_clear": bed_clear,
                        "remote_path": "",
                        "message": "Bambu autoejection project-file publish was blocked by live safety gates.",
                        "step_trace": [
                            *result["step_trace"],
                            {
                                "step": "PROJECT_FILE_GATE",
                                "status": "blocked",
                                "detail": ",".join(blockers),
                            },
                        ],
                    }
                else:
                    manual = _reserve_manual_printer(manager, "ejection")
                    prepare_result = manager.prepare(
                        {
                            "runtime_mode": "live",
                            "bambu_artifact_path": str(standalone_artifact.get("startable_artifact_path") or ""),
                            "public_base_url": req.public_base_url,
                            "subtask_name": f"bambu-eject-{req.position}",
                            "print": {
                                "start_immediately": True,
                                "physical_intent": True,
                                "confirm_physical_print": True,
                                "stop_after_start": False,
                            },
                        }
                    )
                    print_result = (
                        prepare_result.get("print_result")
                        if isinstance(prepare_result.get("print_result"), dict)
                        else {}
                    )
                    _record_manual_printer(manager, manual, (print_result.get("post_publish_status") or {}).get("task_id"))
                    motion_started = bool(prepare_result.get("ok") and print_result.get("ok"))
                    result = {
                        **result,
                        "ok": bool(prepare_result.get("ok") and motion_started),
                        "status": "standalone_motion_started" if motion_started else "blocked",
                        "failure_code": "" if motion_started else str(prepare_result.get("failure_code") or "BAMBU_AUTOEJECTION_PROJECT_FILE_START_FAILED"),
                        "motion_started": motion_started,
                        "will_publish": bool(print_result.get("will_publish")),
                        "published": bool(print_result.get("published")),
                        "remote_path": str(prepare_result.get("upload", {}).get("remote_path") or ""),
                        "prepare_result": prepare_result,
                        "gate_checks": gate_checks,
                        "camera_status": camera_status,
                        "autoejection_operator_checklist": autoejection_operator_checklist,
                        "bed_clear": bed_clear,
                        "message": (
                            "Bambu autoejection artifact was started through the normal project_file path."
                            if motion_started
                            else str(prepare_result.get("message") or "Bambu autoejection project_file start failed.")
                        ),
                        "step_trace": [
                            *result["step_trace"],
                            {
                                "step": "PROJECT_FILE_GATE",
                                "status": "ok",
                                "detail": "approved",
                            },
                            {
                                "step": "PROJECT_FILE_PUBLISH",
                                "status": "published" if motion_started else "blocked",
                                "detail": str(prepare_result.get("status") or prepare_result.get("failure_code") or ""),
                            },
                        ],
                    }
            await services.controller.emit_workspace_result(
                workspace="printer",
                tool="printer.autoejection_test",
                result=result,
                stage=Stage.SPECIMEN,
                module_id="specimen",
                agent="specimen_agent",
                workflow="autoejection_test",
            )
            return result
        consumer_readiness = services._bambu_manipulation_consumer_readiness(mode=req.mode)
        if not consumer_readiness.get("ready"):
            result = {
                "ok": False,
                "tool": "printer.autoejection_test",
                "provider": "bambulab_x2d",
                "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
                "status": "blocked",
                "failure_code": "BAMBU_AUTOEJECTION_CONSUMER_NOT_READY",
                "message": "Bambu autoejection provider is configured, but Manipulation Agent consumer defaults or policy evidence are not ready.",
                "autoejection": autoejection,
                "consumer_readiness": consumer_readiness,
                "autoejection_handoff": {},
                "step_trace": [
                    {"step": "AUTOEJECTION_GATE", "status": "ok", "detail": str(autoejection.get("provider") or "")},
                    {"step": "CONSUMER_READINESS", "status": "blocked", "detail": ",".join(str(item) for item in consumer_readiness.get("blockers", []))},
                ],
            }
            await services.controller.emit_workspace_result(
                workspace="printer",
                tool="printer.autoejection_test",
                result=result,
                stage=Stage.SPECIMEN,
                module_id="specimen",
                agent="specimen_agent",
                workflow="autoejection_test",
            )
            return result
        handoff = services._bambu_autoejection_handoff_payload(
            autoejection,
            position=req.position,
            object_size_mm=[float(item) for item in req.object_size_mm],
            mode=req.mode,
            consumer_readiness=consumer_readiness,
        )
        result = {
            "ok": True,
            "tool": "printer.autoejection_test",
            "provider": "bambulab_x2d",
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "status": "provider_handoff_ready",
            "motion_started": False,
            "requested_start_immediately": bool(req.start_immediately),
            "autoejection": autoejection,
            "consumer_readiness": consumer_readiness,
            "handoff": handoff,
            "autoejection_handoff": handoff,
            "message": (
                "Bambu autoejection provider handoff is ready. No Bambu native G-code artifact was generated "
                "and no robot motion was started by this endpoint."
            ),
            "step_trace": [
                {"step": "AUTOEJECTION_GATE", "status": "ok", "detail": str(autoejection.get("provider") or "")},
                {"step": "PROVIDER_HANDOFF", "status": "ready", "detail": str(autoejection.get("verified_routine_id") or "")},
            ],
        }
        await services.controller.emit_workspace_result(
            workspace="printer",
            tool="printer.autoejection_test",
            result=result,
            stage=Stage.SPECIMEN,
            module_id="specimen",
            agent="specimen_agent",
            workflow="autoejection_test",
        )
        return result

    register_printer(app, services, save_profile, save_finish)
    return (
        get_printer_material_priority,
        post_printer_bambu_autoejection_proof_template,
    )
