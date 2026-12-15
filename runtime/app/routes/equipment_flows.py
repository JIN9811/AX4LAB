"""Equipment flows: AX4LAB web interface."""

from __future__ import annotations

import json
from fastapi import HTTPException
from app.equipment_skill_selection import skill_rows
from utils.equipment_profiles import EquipmentProfile, EquipmentProfileRegistry
from utils.equipment_skill_runtime import SkillContractError, canonical_sha256
from utils.equipment_skill_flow import EquipmentSkillFlowError, EquipmentSkillFlowStore
from utils.equipment_agentic_task import build_utm_compression_flow_template, list_equipment_agentic_tasks
from utils.equipment_vision_tasks import get_equipment_vision_task, list_equipment_vision_tasks
from utils.equipment_computer_use_settings import load_profile_settings, save_profile_settings
from Pyautogui_server_for_window.bridge.computer_use_contract import ComputerUseError, validate_policy
from app.routes.utm_readiness import _windows_utm_readiness_from_bridge


def bind_equipment_flows(services):
    def _equipment_profile_registry() -> EquipmentProfileRegistry:
        """Return the common equipment registry used by Workspace and Agent adapters."""
        return EquipmentProfileRegistry.default(memory_root=services.RUNTIME_PATHS.memory_root)

    def _equipment_skill_flow_store() -> EquipmentSkillFlowStore:
        """Return the shared Profile-bound Skill Flow store used by both editors."""
        return EquipmentSkillFlowStore(services.EQUIPMENT_SKILL_FLOW_PATH)

    def _equipment_skill_flow_payload(
        profile_id: str,
        *,
        requested_run_id: str = "",
        migration_notes_override: list[str] | None = None,
    ) -> dict[str, object]:
        """Return one flow, Runtime IDE projection, catalog, and exact-version readiness."""
        try:
            profile = services._equipment_profile_registry().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        store = services._equipment_skill_flow_store()
        try:
            flow, migration_notes = store.get_with_migration(profile.profile_id)
            graph = store.as_runtime_graph(profile.profile_id)
        except EquipmentSkillFlowError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        skills = [item for item in services._equipment_skill_registry().list() if item.get("target_profile") == profile_id]
        catalog = {
            (str(item.get("skill_id") or ""), str(item.get("version") or "")): item
            for item in skills
            if isinstance(item, dict)
        }
        block_readiness: list[dict[str, object]] = []
        ready = bool(flow.get("blocks"))
        for block in flow.get("blocks", []):
            if not isinstance(block, dict):
                continue
            skill = block.get("skill") if isinstance(block.get("skill"), dict) else {}
            key = (str(skill.get("skill_id") or ""), str(skill.get("skill_version") or ""))
            manifest = catalog.get(key)
            skill_ok = bool(
                manifest
                and manifest.get("lifecycle") == "deployed"
                and manifest.get("enabled") is not False
                and str(manifest.get("target_profile") or "") == profile.profile_id
            )
            vision = block.get("vision") if isinstance(block.get("vision"), dict) else {}
            vision_task_id = str(vision.get("task_id") or "")
            vision_task: dict[str, object] = {}
            if vision_task_id:
                try:
                    vision_task = get_equipment_vision_task(vision_task_id)
                except ValueError:
                    vision_task = {}
            vision_ok = not bool(vision.get("enabled")) or bool(vision_task)
            node_ok = skill_ok and vision_ok
            ready = ready and node_ok
            block_readiness.append(
                {
                    "block_id": block.get("id", ""),
                    "task": str((block.get("agentic") or {}).get("task") or block.get("label") or ""),
                    "skill_id": key[0],
                    "skill_version": key[1],
                    "vision_task_id": vision_task_id,
                    "vision_task_label": str(vision_task.get("label") or ""),
                    "ready": node_ok,
                    "reason": (
                        "deployed"
                        if node_ok
                        else "Skill Slot is unbound"
                        if not key[0] and not key[1]
                        else "Vision Task is unbound"
                        if not vision_ok and not vision_task_id
                        else "selected Vision Task is unavailable"
                        if not vision_ok
                        else "exact deployed Skill version is unavailable for this Profile"
                    ),
                }
            )
        execution: dict[str, object] = {}
        execution_path = services.EQUIPMENT_SKILL_FLOW_RUNTIME_ROOT / f"{profile.profile_id}.json"
        if execution_path.exists():
            try:
                loaded_execution = json.loads(execution_path.read_text(encoding="utf-8"))
                if isinstance(loaded_execution, dict):
                    execution_run_id = str(loaded_execution.get("run_id") or "")
                    if not requested_run_id or execution_run_id == requested_run_id:
                        execution = loaded_execution
            except (OSError, json.JSONDecodeError):
                execution = {}
        completed_nodes = {
            str(item.get("node_id") or "")
            for item in execution.get("transitions", [])
            if isinstance(item, dict) and item.get("success") is not False and item.get("outcome") != "skipped"
        }
        skipped_nodes = {str(item.get("node_id") or "") for item in execution.get("transitions", [])
                         if isinstance(item, dict) and item.get("outcome") == "skipped"}
        active_node = str(execution.get("active_node") or "")
        from device_bridges.lab_equipment.branches import branch_catalog, branch_targets
        branch_modules = branch_catalog(profile_id, equipment_module=profile.equipment_module)
        for node in graph.get("nodes", []):
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id") or "")
            node["runtime_status"] = ("active" if node_id == active_node else "skipped" if node_id in skipped_nodes
                                      else "completed" if node_id in completed_nodes else "idle")
        return {
            "ok": True,
            "profile_id": profile.profile_id,
            "flow": flow,
            "graph": graph,
            "skills": skill_rows(skills, services._equipment_profile_registry()),
            "vision_tasks": list_equipment_vision_tasks(),
            "branch_conditions": branch_modules,
            "branch_modules": branch_modules,
            "branch_targets": branch_targets(profile_id, flow["blocks"], equipment_module=profile.equipment_module),
            "agentic_tasks": list_equipment_agentic_tasks(),
            "flow_templates": [build_utm_compression_flow_template(profile.profile_id)],
            "migration_notes": list(migration_notes_override if migration_notes_override is not None else migration_notes),
            "readiness": {"ready": ready, "blocks": block_readiness},
            "flow_digest": canonical_sha256(flow),
            "execution": execution,
            "workspace_settings": services._equipment_profile_workspace_settings(profile),
        }

    def _equipment_profile_workspace_settings(profile: EquipmentProfile) -> dict[str, object]:
        """Return the persisted Profile preferences, falling back to Profile defaults."""
        profile_settings = load_profile_settings(
            services.RUNTIME_PATHS.memory_root / "equipment_workspace_settings.json",
            profile.profile_id,
        )
        vision_link = profile.vision_link if isinstance(profile.vision_link, dict) else {}
        has_stored_selection = "vision_link_enabled" in profile_settings
        return {
            **profile_settings,
            "vision_link_enabled": (
                bool(profile_settings.get("vision_link_enabled"))
                if has_stored_selection
                else bool(vision_link.get("enabled"))
            ),
            "vision_link_source": "stored" if has_stored_selection else "profile_default",
        }

    def _write_equipment_profile_workspace_settings(
        profile: EquipmentProfile,
        *,
        patch: dict[str, object],
    ) -> dict[str, object]:
        """Persist one Profile's operator preferences without changing its safety contract."""
        save_profile_settings(
            services.RUNTIME_PATHS.memory_root / "equipment_workspace_settings.json",
            profile.profile_id,
            patch,
        )
        return services._equipment_profile_workspace_settings(profile)

    def _equipment_computer_use_endpoint_status() -> dict[str, object]:
        """Inspect the selected route declaration without starting or querying a model."""
        snapshot = services._equipment_skill_model_snapshot()
        try:
            from agents.equipment.computer_use import pin_model

            _adapter, selection = pin_model(services.controller._deps.agent_context, snapshot)
        except ComputerUseError as exc:
            return {
                "ready": False,
                "vision_declared": False,
                "failure_code": exc.code,
                "message": str(exc),
                "provider": str(snapshot.get("provider") or ""),
                "model": str(snapshot.get("model") or ""),
            }
        return {
            "ready": True,
            "vision_declared": True,
            "provider": str(selection.get("provider") or ""),
            "model": str(selection.get("model") or ""),
            "endpoint_sha256": str(selection.get("endpoint_sha256") or ""),
        }

    def _equipment_computer_use_readiness(profile: EquipmentProfile, *, skill_id: str, version: str) -> dict[str, object]:
        """Return passive worker/endpoint/policy gates for the next execution only."""
        settings = services._equipment_profile_workspace_settings(profile)
        blockers: list[dict[str, str]] = []
        gates = {
            "execution_mode_selected": settings.get("execution_mode") == "computer_use",
            "worker_computer_use_v1": False,
            "worker_program_hash_binding": True,
            "endpoint_vision": False,
            "skill_policy": False,
            "skill_postconditions": False,
        }
        if not gates["execution_mode_selected"]:
            blockers.append({
                "code": "execution_mode_required",
                "message": "Select Computer use for the next execution in this Profile's settings.",
            })

        bridge = services._equipment_bridge_for_profile(profile.profile_id)
        connection = bridge.connection_status()
        worker: dict[str, object] = {
            "selected": bool(connection.get("selected")),
            "worker_id": str(connection.get("selected_candidate") or ""),
            "computer_use_v1": False,
            "program_hash_binding": False,
        }
        capability: dict[str, object] = {}
        if not connection.get("selected") or not connection.get("token_configured"):
            blockers.append({
                "code": "computer_use_unavailable",
                "message": "Select and pair a Windows worker before checking computer-use capability.",
            })
        else:
            capability = bridge._live_get(
                "equipment.pyautogui.computer_use_readiness",
                "/capabilities",
                {"runtime_mode": "live"},
            )
            worker["computer_use_v1"] = capability.get("computer_use_v1") is True
            limits = capability.get("computer_use_limits") if isinstance(capability.get("computer_use_limits"), dict) else {}
            worker["program_hash_binding"] = limits.get("program_hash_binding") is True
            gates["worker_computer_use_v1"] = bool(worker["computer_use_v1"])
            if not gates["worker_computer_use_v1"]:
                blockers.append({
                    "code": str(capability.get("failure_code") or "computer_use_unavailable"),
                    "message": str(capability.get("message") or "Selected worker does not advertise computer_use_v1."),
                })

        endpoint = services._equipment_computer_use_endpoint_status()
        gates["endpoint_vision"] = endpoint.get("ready") is True and endpoint.get("vision_declared") is True
        if not gates["endpoint_vision"]:
            blockers.append({
                "code": str(endpoint.get("failure_code") or "endpoint_vision_required"),
                "message": str(endpoint.get("message") or "Selected endpoint must explicitly declare vision input support."),
            })

        skill: dict[str, object] = {
            "skill_id": skill_id,
            "version": version,
            "lifecycle": "",
            "policy_declared": False,
            "policy_valid": False,
            "postconditions_valid": False,
            "program_hash_binding_required": False,
        }
        policy: dict[str, object] | None = None
        if not skill_id or not version:
            blockers.append({"code": "missing_policy", "message": "Select an exact Skill version with a computer-use policy."})
        else:
            try:
                package = services._equipment_skill_registry().get(skill_id, version)
                manifest = package.get("manifest") if isinstance(package.get("manifest"), dict) else {}
                workflow = package.get("workflow") if isinstance(package.get("workflow"), dict) else {}
                raw_policy = workflow.get("computer_use")
                skill["lifecycle"] = str(manifest.get("lifecycle") or "")
                skill["policy_declared"] = isinstance(raw_policy, dict)
                if manifest.get("target_profile") != profile.profile_id:
                    blockers.append({"code": "profile_mismatch", "message": "Selected Skill belongs to another Equipment Profile."})
                if manifest.get("lifecycle") != "deployed" or manifest.get("enabled") is False:
                    blockers.append({"code": "skill_not_deployed", "message": "Computer use requires an enabled deployed Skill version."})
                if isinstance(raw_policy, dict):
                    try:
                        policy = validate_policy(raw_policy)
                        skill["policy_valid"] = True
                        skill["postconditions_valid"] = bool(policy.get("postconditions"))
                    except ComputerUseError as exc:
                        if not isinstance(raw_policy.get("postconditions"), list) or not raw_policy.get("postconditions"):
                            blockers.append({
                                "code": "postconditions_invalid",
                                "message": "Computer-use policy requires at least one valid postcondition.",
                            })
                        else:
                            blockers.append({"code": exc.code, "message": str(exc)})
                else:
                    blockers.append({"code": "missing_policy", "message": "Selected Skill does not declare workflow.computer_use."})
            except SkillContractError as exc:
                blockers.append({"code": "missing_policy", "message": str(exc)})

        gates["skill_policy"] = bool(skill["policy_valid"])
        gates["skill_postconditions"] = bool(skill["postconditions_valid"])
        if policy is not None:
            from agents.equipment.computer_use import computer_use_program_hashes
            try:
                computer_use_program_hashes(package, policy)
            except ComputerUseError as exc:
                blockers.append({"code": exc.code, "message": str(exc)})
            program_postconditions = [
                item for item in policy.get("postconditions", [])
                if isinstance(item, dict) and item.get("type") == "program"
            ]
            binding_required = bool(policy.get("program_ids") or program_postconditions)
            skill["program_hash_binding_required"] = binding_required
            gates["worker_program_hash_binding"] = not binding_required or bool(worker["program_hash_binding"])
            if binding_required and not gates["worker_program_hash_binding"]:
                blockers.append({
                    "code": "program_hash_binding_unavailable",
                    "message": "Selected worker must advertise computer_use_limits.program_hash_binding for this Skill policy.",
                })

        return {
            "ok": not blockers,
            "ready": not blockers,
            "status": "ready" if not blockers else "blocked",
            "schema": "ax4lab.equipment_computer_use.readiness.v1",
            "profile_id": profile.profile_id,
            "non_actuating": True,
            "settings": settings,
            "worker": worker,
            "endpoint": endpoint,
            "skill": skill,
            "gates": gates,
            "blockers": blockers,
        }

    def _equipment_profile_state(profile_id: str) -> dict[str, object]:
        """Build token-safe state for one selected common equipment profile."""
        try:
            profile = services._equipment_profile_registry().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        bridge = services._equipment_bridge_for_profile(profile_id)
        connection = bridge.connection_status()
        readiness = _windows_utm_readiness_from_bridge(bridge)
        profile_status = bridge.utm_profile_status()
        return {
            "ok": True,
            "profile": profile.to_safe_dict(),
            "connection": {
                "selected_candidate": connection.get("selected_candidate", ""),
                "selected": bool(connection.get("selected")),
                "token_configured": bool(connection.get("token_configured")),
                "status": str(connection.get("status") or "unknown"),
            },
            "readiness": readiness,
            "programs": bridge.list_programs({"runtime_mode": "test"}).get("programs", []),
            "utm_profile": profile_status,
            "evidence": services._equipment_profile_metadata(profile_id).get("last_windows_utm_protocol_result", {}),
            "workspace_settings": services._equipment_profile_workspace_settings(profile),
        }

    return (
        _equipment_profile_registry,
        _equipment_skill_flow_store,
        _equipment_skill_flow_payload,
        _equipment_profile_workspace_settings,
        _write_equipment_profile_workspace_settings,
        _equipment_computer_use_endpoint_status,
        _equipment_computer_use_readiness,
        _equipment_profile_state,
    )
