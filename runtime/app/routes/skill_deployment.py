"""Skill deployment: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from typing import Any
from fastapi import FastAPI, HTTPException
from utils.equipment_profiles import DEFAULT_UTM_PROFILE_ID
from utils.equipment_skill_runtime import SkillContractError, canonical_sha256
from utils.equipment_runtime_service import EquipmentRuntimeService
from app.equipment_requests import (
    EquipmentSkillSplitConfirmRequest,
    EquipmentSkillDeploymentRequest,
    EquipmentSkillEnabledRequest,
    EquipmentSkillTestRequest,
)
from app.routes.skill_jobs import _EquipmentSkillDeploymentStopped, _equipment_skill_success
from app.routes.skill_teaching import _skill_contract_http_error


def install_skill_deployment(app: FastAPI, services):
    @app.post("/api/equipment/skills/{skill_id}/{version}/split-proposal/{proposal_id}/confirm")
    async def post_equipment_skill_split_confirm(skill_id: str, version: str, proposal_id: str,
                                               req: EquipmentSkillSplitConfirmRequest, profile_id: str = ""):
        try:
            service, _, _, _ = services._skill_split_source(skill_id, version, profile_id)
            result = await asyncio.to_thread(service.apply, skill_id, version, proposal_id, confirmed=req.confirm_create)
            return {"ok": True, "result": result}
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    @app.post("/api/equipment/skills/{skill_id}/{version}/compile")
    async def post_equipment_skill_compile(skill_id: str, version: str) -> dict[str, Any]:
        try:
            return _equipment_skill_success(services._equipment_skill_registry().compile(skill_id, version))
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    @app.post("/api/equipment/skills/{skill_id}/{version}/validate")
    async def post_equipment_skill_validate(skill_id: str, version: str) -> dict[str, Any]:
        try:
            return services._equipment_skill_registry().validate(skill_id, version)
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    def _execute_equipment_skill_deployment(
        skill_id: str,
        version: str,
        req: EquipmentSkillDeploymentRequest,
        *,
        progress_callback: Any = None,
        stop_requested: Any = None,
    ) -> dict[str, Any]:
        registry = services._equipment_skill_registry()
        try:
            if callable(progress_callback):
                progress_callback("COMPILING", 10, "Compiling saved Skill workflow")
            package = registry.compile(skill_id, version)
            if callable(stop_requested) and stop_requested():
                raise _EquipmentSkillDeploymentStopped("Skill deployment stopped after compile")
            if callable(progress_callback):
                progress_callback("VALIDATING", 25, "Validating exact compiled Skill package")
            package = registry.validate(skill_id, version)["package"]
            if callable(stop_requested) and stop_requested():
                raise _EquipmentSkillDeploymentStopped("Skill deployment stopped after validation")
            programs = [dict(item) for item in package.get("programs", []) if isinstance(item, dict)]
            if not programs:
                raise SkillContractError("Skill has no compiled programs to deploy")
            expected_hashes = {str(item.get("program_id") or ""): canonical_sha256(item) for item in programs}
            deployment_digest = canonical_sha256(expected_hashes)
            if callable(progress_callback):
                progress_callback("PACKAGING", 35, f"Prepared {len(programs)} exact program segment(s)")
            if req.deployment_sha256 and req.deployment_sha256.lower() != deployment_digest:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "ok": False,
                        "failure_code": "SKILL_DEPLOYMENT_HASH_MISMATCH",
                        "message": "Requested deployment hash does not match the validated Skill package.",
                        "expected_sha256": deployment_digest,
                    },
                )
            runtime_service = services._equipment_runtime_service()
            runtime_execution = runtime_service.begin(
                sequence_id=f"skill-deploy-{skill_id}-{version}-{deployment_digest[:12]}",
                run_id=f"skill-deploy-{skill_id}-{version}",
                experiment_id="equipment-skill-deployment",
                specimen_id="skill-package",
                profile_id=str(package["manifest"].get("target_profile") or "generic_equipment"),
                mode="live",
                worker={"worker_id": req.bridge_id, "kind": "windows_pyautogui"},
                execution_ref={"type": "skill", "skill_id": skill_id, "version": version, "operation": "deploy"},
                metadata={
                    "operation": "deploy",
                    "deployment": {
                        "bridge_id": req.bridge_id,
                        "sha256": deployment_digest,
                        "program_sha256": expected_hashes,
                    },
                },
            )
            if runtime_execution.get("lifecycle") == "RESOLVING":
                runtime_execution = runtime_service.transition(
                    runtime_execution["execution_id"],
                    "PREFLIGHT",
                    status="preflight",
                    detail="validated Skill package and exact deployment hashes accepted",
                )
                runtime_execution = runtime_service.transition(
                    runtime_execution["execution_id"],
                    "EXECUTING",
                    status="deploying",
                    detail=f"registering {len(programs)} deterministic program segment(s)",
                )
            bridge = services._equipment_bridge_for_profile(str(package["manifest"]["target_profile"]))
            registered: list[str] = []
            for index, program in enumerate(programs, start=1):
                if callable(stop_requested) and stop_requested():
                    for registered_id in reversed(registered):
                        bridge.delete_program(
                            {
                                "program_id": registered_id,
                                "bridge_id": req.bridge_id,
                                "force_live_bridge": True,
                            }
                        )
                    runtime_service.transition(
                        runtime_execution["execution_id"],
                        "ABORTED",
                        status="stopped",
                        detail="Skill deployment stopped at a program boundary",
                        completion={"ok": False, "status": "stopped"},
                    )
                    raise _EquipmentSkillDeploymentStopped("Skill deployment stopped before the next program segment")
                program_id = str(program.get("program_id") or "")
                if callable(progress_callback):
                    progress_callback(
                        "REGISTERING",
                        35 + int((index - 1) * 50 / max(1, len(programs))),
                        f"Registering program segment {index}/{len(programs)}",
                    )
                result = bridge.register_program(
                    {"program": program, "bridge_id": req.bridge_id, "force_live_bridge": True}
                )
                actual_hash = str(result.get("program_sha256") or "").lower()
                if not result.get("ok") or actual_hash != expected_hashes.get(program_id):
                    for registered_id in reversed(registered):
                        bridge.delete_program(
                            {
                                "program_id": registered_id,
                                "bridge_id": req.bridge_id,
                                "force_live_bridge": True,
                            }
                        )
                    runtime_service.transition(
                        runtime_execution["execution_id"],
                        "BLOCKED",
                        status="blocked",
                        detail=str(result.get("message") or f"Bridge rejected exact program {program_id}."),
                        failure={
                            "failure_code": "SKILL_DEPLOYMENT_HASH_MISMATCH"
                            if result.get("ok")
                            else "SKILL_BRIDGE_REGISTRATION_FAILED",
                            "program_id": program_id,
                        },
                        completion={"ok": False, "status": "blocked"},
                    )
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "ok": False,
                            "failure_code": "SKILL_DEPLOYMENT_HASH_MISMATCH"
                            if result.get("ok")
                            else "SKILL_BRIDGE_REGISTRATION_FAILED",
                            "message": str(result.get("message") or f"Bridge rejected exact program {program_id}."),
                            "program_id": program_id,
                            "expected_sha256": expected_hashes.get(program_id),
                            "actual_sha256": actual_hash,
                        },
                    )
                registered.append(program_id)
                if callable(progress_callback):
                    progress_callback(
                        "REGISTERING",
                        35 + int(index * 50 / max(1, len(programs))),
                        f"Registered program segment {index}/{len(programs)}",
                    )
            if callable(progress_callback):
                progress_callback("VERIFYING", 90, "Verifying Worker hashes against the validated Skill")
            runtime_execution = runtime_service.transition(
                runtime_execution["execution_id"],
                "VERIFYING",
                status="verifying",
                detail="worker hashes match the validated Skill package",
                evidence=[
                    {"kind": "deployed_program", "program_id": program_id, "sha256": expected_hashes[program_id]}
                    for program_id in registered
                ],
            )
            deployed = registry.mark_deployed(
                skill_id,
                version,
                bridge_id=req.bridge_id,
                deployment_sha256=deployment_digest,
                program_sha256=expected_hashes,
            )
            runtime_execution = runtime_service.transition(
                runtime_execution["execution_id"],
                "COMPLETED",
                status="verified_complete",
                detail="validated Skill programs deployed with exact hashes",
                completion={"ok": True, "status": "verified_complete"},
                handoff={"status": "deployment_ready", "worker_id": req.bridge_id},
                metadata={
                    **dict(runtime_execution.get("metadata") or {}),
                    "deployment": dict(deployed["manifest"]["deployment"]),
                },
            )
            if callable(progress_callback):
                progress_callback("DEPLOYED", 100, "Validated Skill deployed with exact Worker hashes")
            return _equipment_skill_success(
                {
                    **deployed,
                    "equipment_runtime_execution": runtime_execution,
                    "equipment_runtime_projection": EquipmentRuntimeService.project(runtime_execution),
                }
            )
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    @app.post("/api/equipment/skills/{skill_id}/{version}/deploy")
    async def post_equipment_skill_deploy(
        skill_id: str,
        version: str,
        req: EquipmentSkillDeploymentRequest,
    ) -> dict[str, Any]:
        return _execute_equipment_skill_deployment(skill_id, version, req)

    @app.post("/api/equipment/skills/{skill_id}/{version}/enabled")
    async def post_equipment_skill_enabled(
        skill_id: str,
        version: str,
        req: EquipmentSkillEnabledRequest,
    ) -> dict[str, Any]:
        try:
            return _equipment_skill_success(services._equipment_skill_registry().set_enabled(skill_id, version, req.enabled))
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    @app.post("/api/equipment/skills/{skill_id}/{version}/test")
    async def post_equipment_skill_test(
        skill_id: str,
        version: str,
        req: EquipmentSkillTestRequest,
    ) -> dict[str, Any]:
        registry = services._equipment_skill_registry()
        try:
            package = registry.get(skill_id, version)
            manifest = package["manifest"]
            if manifest.get("lifecycle") != "deployed" or manifest.get("enabled") is False:
                raise SkillContractError("exact Skill version must be deployed and enabled before test")
            runtime_mode = str(req.runtime_mode or "dry_run").strip().lower()
            is_raw_csv_skill = skill_id == "utm_save_raw_data"
            if is_raw_csv_skill:
                if req.export_context is None:
                    raise HTTPException(status_code=422, detail="utm_save_raw_data requires export_context")
                if req.export_context.mode != runtime_mode:
                    raise HTTPException(status_code=422, detail="export_context.mode must match runtime_mode")
                if runtime_mode in {"test", "live"} and not req.confirm_execute:
                    raise HTTPException(status_code=422, detail=f"{runtime_mode} Raw CSV execution requires confirm_execute=true")
            elif runtime_mode == "live" and not req.confirm_execute:
                raise SkillContractError("live Skill test requires confirm_execute=true")
            bridge = services._equipment_bridge_for_profile(str(manifest.get("target_profile") or DEFAULT_UTM_PROFILE_ID))
            bridge_id = str(package.get("manifest", {}).get("deployment", {}).get("bridge_id") or "")
            results: list[dict[str, Any]] = []
            for index, program_id in enumerate(package["workflow"].get("program_ids", []), start=1):
                execution_payload: dict[str, Any] = {
                    "program_id": str(program_id),
                    "runtime_mode": runtime_mode,
                    "confirm_execute": bool(req.confirm_execute),
                    "bridge_id": bridge_id,
                    "force_live_bridge": True,
                    "sequence_id": f"skill-test-{skill_id}-{version}-{index:03d}",
                }
                if is_raw_csv_skill and req.export_context is not None:
                    execution_payload["export_context"] = req.export_context.model_dump()
                runtime_placeholders = set(re.findall(r"\{([A-Za-z][A-Za-z0-9_]*)\}", json.dumps(package.get("workflow", {}), default=str)))
                runtime_values = {
                    key: value
                    for key, value in (req.runtime_context or {}).items()
                    if key in runtime_placeholders and isinstance(value, (str, int, float, bool))
                }
                if runtime_values:
                    execution_payload["runtime_values"] = runtime_values
                if program_id != "utm_stop_or_abort_v1" and not is_raw_csv_skill and runtime_mode != "dry_run":
                    result = services._manual_windows_run(bridge, execution_payload)
                else:
                    result = bridge.run(execution_payload)
                results.append(result)
                if not result.get("ok"):
                    break
            ok = bool(results) and all(item.get("ok") for item in results)
            summary = {
                "schema": "atr.equipment_skill_test.v1",
                "ok": ok,
                "status": "passed" if ok else "failed",
                "runtime_mode": runtime_mode,
                "program_results": results,
                "tested_at": datetime.now(timezone.utc).isoformat(),
            }
            registry.record_test(skill_id, version, summary)
            if not ok:
                raise HTTPException(status_code=409, detail=summary)
            return summary
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    @app.delete("/api/equipment/skills/{skill_id}/{version}")
    async def delete_equipment_skill(skill_id: str, version: str) -> dict[str, Any]:
        registry = services._equipment_skill_registry()
        try:
            package = registry.get(skill_id, version)
            if package["manifest"].get("lifecycle") == "deployed":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "ok": False,
                        "failure_code": "SKILL_DISABLE_REQUIRED",
                        "message": "deployed Skill must be disabled before deletion",
                    },
                )
            bridge = services._equipment_bridge_for_profile(str(package["manifest"].get("target_profile") or DEFAULT_UTM_PROFILE_ID))
            bridge_id = str(package.get("manifest", {}).get("deployment", {}).get("bridge_id") or "")
            for program_id in package["workflow"].get("program_ids", []):
                result = bridge.delete_program(
                    {
                        "program_id": str(program_id),
                        "bridge_id": bridge_id,
                        "force_live_bridge": True,
                    }
                )
                if not result.get("ok") and result.get("failure_code") != "PYAUTOGUI_PROGRAM_NOT_FOUND":
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "ok": False,
                            "failure_code": "SKILL_BRIDGE_DELETE_FAILED",
                            "program_id": str(program_id),
                            "message": result.get("message") or "Bridge program deletion failed.",
                        },
                    )
            return registry.delete(skill_id, version)
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc

    return _execute_equipment_skill_deployment
