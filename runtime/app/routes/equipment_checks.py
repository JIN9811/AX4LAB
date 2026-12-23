"""Equipment checks: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from orchestrator.state import Stage
from utils.equipment_profiles import (
    DEFAULT_UTM_PROFILE_ID,
    EquipmentProfileStore,
    scoped_equipment_profile_id,
    build_execution_contract,
)
from app.equipment_requests import (
    EquipmentProfileActionRequest,
    WindowsBridgeRequestLogRequest,
    WindowsBridgeProofPackageVerifyRequest,
    WindowsBridgeCompletionAuditRequest,
    WindowsBridgeVisionProofDraftRequest,
)
from app.routes.utm_readiness import (
    _windows_bridge_request_log_from_bridge,
    _windows_utm_readiness_from_bridge,
)
from app.routes.equipment_profiles import _equipment_vision_link_request


def install_equipment_checks(app: FastAPI, services):
    @app.post("/api/equipment/profiles/{profile_id}/test")
    async def post_equipment_profile_test(profile_id: str, req: EquipmentProfileActionRequest) -> dict[str, object]:
        """Run a registered profile through the existing bridge simulation contract."""
        if not req.confirm_execute:
            raise HTTPException(status_code=400, detail="confirm_execute=true is required for equipment profile tests")
        try:
            profile = services._equipment_profile_registry().get(profile_id)
            contract = build_execution_contract(
                profile,
                runtime_mode="test",
                bridge_config={},
                program_id=req.program_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404 if profile_id != DEFAULT_UTM_PROFILE_ID else 400, detail=str(exc)) from exc
        bridge = services._equipment_bridge()
        workspace_settings = services._equipment_profile_workspace_settings(profile)
        vision_link_request = _equipment_vision_link_request(
            profile,
            runtime_mode="test",
            requested=(
                req.vision_link_enabled
                if req.vision_link_enabled is not None
                else bool(workspace_settings.get("vision_link_enabled"))
            ),
        )
        payload: dict[str, object] = {
            "runtime_mode": "test",
            "run_id": services.controller._state.run_id,
            "sequence_id": f"equipment-profile-test-{profile_id}",
            "specimen_id": str(services.controller._state.current_experiment_spec.get("specimen_id") or "specimen-test"),
            "program_id": contract.program_id,
            "simulate_utm_protocol": contract.simulate_utm_protocol,
            "confirm_setup_gui_execute": True,
            "command": f"{profile.label} simulated protocol test",
            "vision_link_enabled": vision_link_request["effective"],
            "vision_link_request": vision_link_request,
        }
        result = bridge.run(payload)
        screenshot_result = bridge.screenshot(
            {
                "runtime_mode": "test",
                "run_id": services.controller._state.run_id,
                "checkpoint": f"{profile_id}_protocol_test",
            }
        ) if req.include_screenshot else {}
        request_log = bridge.request_log({"runtime_mode": "test"})
        screenshot_artifact = screenshot_result.get("artifact") if isinstance(screenshot_result.get("artifact"), dict) else {}
        evidence = {
            "screenshot": (
                result.get("screenshot_path")
                or result.get("screen_evidence_path")
                or screenshot_result.get("screenshot_path")
                or screenshot_result.get("path")
                or screenshot_result.get("artifact_path")
                or screenshot_artifact.get("local_path")
                or screenshot_artifact.get("path")
                or ""
            ),
            "request_log": request_log.get("request_log") or request_log.get("path") or "",
            "csv": result.get("csv_path") or result.get("utm_csv_path") or result.get("result_file") or "",
        }
        missing = [key for key in contract.required_evidence if not evidence.get(key)]
        response = {
            "ok": bool(result.get("ok")) and not missing,
            "profile": contract.to_safe_dict(),
            "mode": "test",
            "simulation": True,
            "result": result,
            "screenshot_result": screenshot_result,
            "evidence": evidence,
            "vision_link_request": vision_link_request,
            "analysis_handoff": {"status": "ready" if bool(result.get("ok")) and not missing else "blocked", "missing_evidence": missing},
        }
        services._store_equipment_profile_evidence("last_windows_utm_protocol_result", response)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.profile.test",
            result=response,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="equipment_profile_test",
            node_event=True,
        )
        return response

    @app.get("/api/equipment/windows/config")
    async def get_windows_equipment_config() -> dict[str, object]:
        """Return saved Windows PyAutoGUI bridge configuration status."""
        bridge = services._equipment_bridge()
        status = bridge.connection_status()
        programs = bridge.list_programs({"runtime_mode": "test"})
        profile = bridge.utm_profile_status()
        readiness = _windows_utm_readiness_from_bridge(bridge)
        metadata = services._equipment_profile_metadata()
        evidence_audit = services._windows_utm_evidence_audit_from_metadata(metadata, run_id=services.controller._state.run_id)
        request_audit = _windows_bridge_request_log_from_bridge(bridge, runtime_mode="test", confirm_live=False)
        live_validation = metadata.get("last_windows_utm_live_validation")
        if not isinstance(live_validation, dict):
            live_validation = {}
        completion_audit = metadata.get("last_windows_utm_completion_audit")
        if not isinstance(completion_audit, dict):
            completion_audit = {}
        vision_proof_draft = metadata.get("last_windows_utm_vision_proof_draft")
        if not isinstance(vision_proof_draft, dict):
            vision_proof_draft = {}
        return {
            "ok": True,
            "connection": status,
            "programs": programs.get("programs", []),
            "utm_profile": profile,
            "utm_readiness": readiness,
            "utm_evidence_audit": evidence_audit,
            "utm_live_validation": live_validation,
            "utm_completion_audit": completion_audit,
            "utm_vision_proof_draft": vision_proof_draft,
            "request_audit": request_audit,
        }

    @app.get("/api/equipment/windows/readiness")
    async def get_windows_equipment_readiness() -> dict[str, object]:
        """Return passive UTM readiness gates for the Equipment workspace."""
        return _windows_utm_readiness_from_bridge(services._equipment_bridge())

    def evidence_for_run(run_id: str) -> tuple[dict, str, bool]:
        current = services.controller._state.run_id
        metadata = services._equipment_profile_metadata()
        if not run_id or run_id == current:
            return metadata, current, False
        standalone = metadata.get("last_windows_utm_standalone")
        if (isinstance(standalone, dict) and isinstance(standalone.get("metadata"), dict)
                and (standalone.get("run_id") == run_id or (
                    not run_id.startswith("utm-validation-") and standalone.get("named_run_id") == run_id
                ))):
            # Older clients ask for the latest named run. A validation link
            # can resolve only its own receipt, never the latest named one.
            return standalone["metadata"], standalone.get("source_run_id", run_id), True
        raise HTTPException(404, "No Windows evidence for this run in the selected equipment profile")

    @app.get("/api/equipment/windows/evidence-audit")
    async def get_windows_equipment_evidence_audit(run_id: str = "") -> dict[str, object]:
        """Review this experiment or an explicitly named standalone validation."""
        metadata, selected, _ = evidence_for_run(run_id)
        return services._windows_utm_evidence_audit_from_metadata(metadata, run_id=selected)

    @app.get("/api/equipment/windows/proof-package")
    async def get_windows_equipment_proof_package(run_id: str = "") -> dict[str, object]:
        """Build a non-actuating proof package for the selected Windows UTM run."""
        metadata, selected, standalone = evidence_for_run(run_id)
        bridge = services._equipment_bridge()
        readiness = _windows_utm_readiness_from_bridge(bridge)
        package = services._windows_utm_proof_package_from_metadata(
            metadata,
            run_id=selected,
            passive_readiness=readiness,
        )
        package["equipment_profile_id"] = scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
        if standalone:
            # Legacy packages used only the dispatch run as their storage ID.
            receipt = metadata.get("last_windows_utm_physical_validation")
            if isinstance(receipt, dict) and receipt.get("validation_id"):
                package["validation_id"] = receipt["validation_id"]
        package = services._persist_windows_utm_proof_package(package)
        if standalone:
            metadata["last_windows_utm_proof_package"] = package
            return package
        services._store_equipment_profile_evidence("last_windows_utm_proof_package", package)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.live_proof_package",
            result=package,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_proof_package",
            node_event=False,
        )
        return package

    @app.post("/api/equipment/windows/proof-package/verify")
    async def post_windows_equipment_verify_proof_package(req: WindowsBridgeProofPackageVerifyRequest) -> dict[str, object]:
        """Re-verify a persisted Windows UTM proof package and its local artifacts."""
        package, load_info = services._load_windows_utm_proof_package_for_verify(req.path, use_current=req.use_current)
        result = services._verify_windows_utm_proof_package(package, load_info=load_info)
        services._store_equipment_profile_evidence("last_windows_utm_proof_package_verification", result)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.live_proof_package.verify",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_proof_package_verify",
            node_event=False,
        )
        return result

    @app.post("/api/equipment/windows/completion-audit")
    async def post_windows_equipment_completion_audit(req: WindowsBridgeCompletionAuditRequest) -> dict[str, object]:
        """Run the strict final Improvement 05 completion audit against a proof package."""
        result = services._windows_utm_completion_audit(req.path, use_current=req.use_current, latest=req.latest)
        result = services._persist_windows_utm_completion_audit(result)
        services._store_equipment_profile_evidence("last_windows_utm_completion_audit", result)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.improvement05_completion_audit",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_completion_audit",
            node_event=False,
        )
        return result

    @app.post("/api/equipment/windows/vision-proof-draft")
    async def post_windows_equipment_vision_proof_draft(req: WindowsBridgeVisionProofDraftRequest) -> dict[str, object]:
        """Build a non-actuating Vision proof JSON draft from current runtime evidence."""
        result = services._windows_utm_vision_proof_draft(
            services._equipment_profile_metadata(),
            observations=(dict(services.controller._state.latest_observations) if
                          (scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()) ==
                          ((services.controller._state.current_experiment_spec or {}).get("equipment_profile_id") or DEFAULT_UTM_PROFILE_ID) else {}),
            run_id=req.run_id,
            specimen_id=req.specimen_id,
        )
        services._store_equipment_profile_evidence("last_windows_utm_vision_proof_draft", result)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.vision_proof_draft",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_vision_proof_draft",
            node_event=False,
        )
        return result

    @app.post("/api/equipment/windows/request-log")
    async def post_windows_equipment_request_log(req: WindowsBridgeRequestLogRequest) -> dict[str, object]:
        """Return Windows bridge request-audit events for setup/live evidence review."""
        result = _windows_bridge_request_log_from_bridge(
            services._equipment_bridge(),
            runtime_mode=req.runtime_mode,
            confirm_live=req.confirm_live,
        )
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.request_log",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_request_audit",
            node_event=True,
        )
        return result
