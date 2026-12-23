"""Equipment profiles: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import copy
import threading
import uuid
from datetime import datetime, timezone
from typing import Any
from fastapi import FastAPI, HTTPException, Request
from agents.equipment.agent import LabEquipmentAgent
from orchestrator.state import Mode, Stage
from utils.equipment_profiles import (
    DEFAULT_UTM_PROFILE_ID,
    EquipmentProfile,
    EquipmentProfileStore,
    scoped_equipment_profile_id,
)
from utils.equipment_skill_runtime import canonical_sha256
from utils.equipment_skill_flow import EquipmentSkillFlowError, normalize_equipment_skill_flow
from Pyautogui_server_for_window.bridge.computer_use_contract import ComputerUseError
from app.equipment_requests import (
    EquipmentPreflightRequest,
    EquipmentAgenticRunRequest,
    EquipmentProfileSettingsRequest,
    EquipmentProfileCreateRequest,
    EquipmentProfileApplyRequest,
    EquipmentProfileDeleteRequest,
    EquipmentSkillFlowSaveRequest,
)
from app.device_selection import ensure_idle as _selection_idle
from app.settings_lab import register_equipment
from app.routes.skill_jobs import _EQUIPMENT_SKILL_AUTHORING_THREADS, _EQUIPMENT_SKILL_DEPLOYMENT_THREADS


def _equipment_vision_link_request(
    profile: EquipmentProfile,
    *,
    runtime_mode: str,
    requested: bool | None,
) -> dict[str, bool]:
    """Resolve one UI request without weakening a Profile-required Vision gate."""
    vision_link = profile.vision_link if isinstance(profile.vision_link, dict) else {}
    profile_enabled = bool(vision_link.get("enabled"))
    required_modes = {
        str(mode).strip().lower()
        for mode in vision_link.get("required_modes", [])
        if str(mode).strip()
    }
    required = str(runtime_mode or "").strip().lower() in required_modes
    requested_value = profile_enabled if requested is None else bool(requested)
    return {
        "requested": requested_value,
        "profile_enabled": profile_enabled,
        "required": required,
        "effective": profile_enabled and (required or requested_value),
    }


def install_equipment_profiles(app: FastAPI, services):
    @app.get("/api/equipment/profiles")
    async def get_equipment_profiles() -> dict[str, object]:
        """List registered equipment profiles without exposing bridge secrets."""
        registry = services._equipment_profile_registry()
        return {
            "ok": True,
            "selected_profile_id": registry.selected_id,
            "selection_revision": registry.selection_revision,
            "experiment_utm_off": registry.experiment_utm_off,
            "selection_applied": registry.selection_applied,
            "profiles": [profile.to_safe_dict() for profile in registry.list()],
        }

    @app.post("/api/equipment/profiles")
    async def create_equipment_profile(req: EquipmentProfileCreateRequest) -> dict[str, object]:
        try:
            profile = EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).create(
                req.label, manufacturer=req.manufacturer, model=req.model, equipment_module=req.equipment_module)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "profile": profile.to_safe_dict()}

    @app.post("/api/equipment/profiles/{profile_id}/apply")
    async def apply_equipment_profile(request: Request, profile_id: str, req: EquipmentProfileApplyRequest) -> dict[str, object]:
        """Persist the chosen device, never execute equipment or retarget an active run."""
        from app.device_selection import local
        local(request)
        _selection_idle(services.controller)
        if req.revision is None:
            raise HTTPException(409, "Reload the workspace to review the current selection.")
        if not req.confirmed:
            raise HTTPException(422, "Confirm the equipment selection first.")
        with services._EQUIPMENT_AGENTIC_RUN_GUARD:
            if services._equipment_jobs_busy():
                raise HTTPException(status_code=409, detail="Apply is unavailable while a run or equipment job is active")
            try:
                services._equipment_profile_registry().get(profile_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            bridge = services._equipment_bridge(profile_id=profile_id)
            with EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).edit_selection() as data:
                if data.get("experiment_revision", 0) != req.revision:
                    raise HTTPException(409, "Device selection changed. Refresh and review again.")
                services._equipment_profile_registry().get(profile_id)
                connection = bridge.connection_status()
                worker_id = req.worker_id.strip() or str(connection.get("selected_candidate") or "")
                candidate = next((item for item in connection.get("candidates", []) if item["candidate_alias"] == worker_id), None)
                if not candidate or not candidate.get("token_configured"):
                    raise HTTPException(status_code=409, detail="Pair and select a Worker for this profile first")
                # The bridge can select a new worker before Apply. Compare its
                # stable public settings with the last application, ignoring
                # observation timestamps and the current picker state.
                worker_binding = canonical_sha256([profile_id, {key: candidate.get(key) for key in (
                    "candidate_alias", "bridge_url", "host", "port", "platform", "scope",
                    "managed_local", "allow_live_execute",
                )}])
                if (not data.get("selection_applied") or data.get("selected_profile_id") != profile_id
                        or connection.get("selected_candidate") != worker_id
                        or data.get("applied_worker_binding") != worker_binding):
                    selected = bridge.select_candidate({"candidate_alias": worker_id})
                    if not selected.get("ok"):
                        raise HTTPException(status_code=409, detail="Worker selection failed")
                    data.update(selected_profile_id=profile_id, selection_applied=True,
                                applied_worker_binding=worker_binding, experiment_revision=req.revision + 1)
            return {"ok": True, "profile_id": profile_id, "worker_id": worker_id, "status": "applied",
                    "selection_revision": data.get("experiment_revision", 0), "experiment_utm_off": bool(data.get("experiment_utm_off")),
                    "non_actuating": True}

    @app.delete("/api/equipment/profiles/{profile_id}")
    async def delete_equipment_profile(profile_id: str, req: EquipmentProfileDeleteRequest) -> dict[str, object]:
        """Remove a confirmed custom profile from selection; retain all historical data."""
        if not req.confirmed:
            raise HTTPException(status_code=422, detail="Confirm profile deletion first")
        with services._EQUIPMENT_AGENTIC_RUN_GUARD:
            if (services.controller.snapshot().get("is_running") or services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES or services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES.get(profile_id)
                    or _EQUIPMENT_SKILL_AUTHORING_THREADS or _EQUIPMENT_SKILL_DEPLOYMENT_THREADS):
                raise HTTPException(status_code=409, detail="Delete is unavailable while a run or equipment job is active")
            try:
                services._equipment_profile_registry().get(profile_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            store = EquipmentProfileStore(services.RUNTIME_PATHS.memory_root)
            try:
                store.delete(profile_id)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"ok": True, "profile_id": profile_id, "selected_profile_id": store.selected_id(),
                    "historical_data_preserved": True, "non_actuating": True}

    def _equipment_profile_metadata(profile_id: str = "") -> dict[str, Any]:
        """Never present an old instrument's evidence as this instrument's result."""
        viewed = profile_id or scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
        actual = (services.controller._state.current_experiment_spec or {}).get("equipment_profile_id") or DEFAULT_UTM_PROFILE_ID
        metadata = services.controller._state.run_metadata
        result = {key: value for key, value in metadata.items() if key != "equipment_workspace_evidence"} if viewed == actual else {}
        result.update(metadata.get("equipment_workspace_evidence", {}).get(viewed, {}))
        return result

    def _store_equipment_profile_evidence(key: str, value: dict[str, Any]) -> None:
        """Workspace checks do not overwrite evidence belonging to another device."""
        profile_id = scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
        actual = (services.controller._state.current_experiment_spec or {}).get("equipment_profile_id") or DEFAULT_UTM_PROFILE_ID
        if profile_id == actual:
            services.controller._state.run_metadata[key] = value
        else:
            services.controller._state.run_metadata.setdefault("equipment_workspace_evidence", {}).setdefault(profile_id, {})[key] = value

    @app.get("/api/equipment/profiles/{profile_id}/state")
    async def get_equipment_profile_state(profile_id: str) -> dict[str, object]:
        """Return selected profile connection, readiness, programs, and evidence."""
        return services._equipment_profile_state(profile_id)

    @app.post("/api/equipment/profiles/{profile_id}/settings")
    async def post_equipment_profile_settings(
        profile_id: str,
        req: EquipmentProfileSettingsRequest,
    ) -> dict[str, object]:
        """Persist operator preferences for a registered equipment Profile."""
        try:
            profile = services._equipment_profile_registry().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        patch = {field: getattr(req, field) for field in req.model_fields_set}
        if "vision_link_enabled" in patch and patch["vision_link_enabled"] is None:
            raise HTTPException(status_code=422, detail="vision_link_enabled must be a boolean")
        try:
            with services._EQUIPMENT_AGENTIC_RUN_GUARD:
                workspace_settings = services._write_equipment_profile_workspace_settings(profile, patch=patch)
        except ComputerUseError as exc:
            raise HTTPException(
                status_code=422,
                detail={"ok": False, "failure_code": exc.code, "message": str(exc)},
            ) from exc
        return {
            "ok": True,
            "profile_id": profile.profile_id,
            "workspace_settings": workspace_settings,
            "non_actuating": True,
            "applies_to": "next_execution",
        }

    register_equipment(app, services)

    @app.get("/api/equipment/profiles/{profile_id}/computer-use-readiness")
    async def get_equipment_profile_computer_use_readiness(
        profile_id: str,
        skill_id: str = "",
        version: str = "",
    ) -> dict[str, object]:
        """Inspect next-execution computer-use gates without inference or actuation."""
        try:
            profile = services._equipment_profile_registry().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return services._equipment_computer_use_readiness(profile, skill_id=skill_id.strip(), version=version.strip())

    @app.get("/api/equipment/profiles/{profile_id}/skill-flow")
    async def get_equipment_profile_skill_flow(
        profile_id: str,
        run_id: str = "",
    ) -> dict[str, object]:
        """Return the canonical Skill Flow shared by Equipment Workspace and Runtime IDE."""
        return services._equipment_skill_flow_payload(profile_id, requested_run_id=run_id)

    @app.put("/api/equipment/profiles/{profile_id}/skill-flow")
    async def put_equipment_profile_skill_flow(
        profile_id: str,
        req: EquipmentSkillFlowSaveRequest,
    ) -> dict[str, object]:
        """Validate and atomically save one Profile-bound Skill Flow."""
        with services._EQUIPMENT_AGENTIC_RUN_GUARD:
            if profile_id in services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES:
                raise HTTPException(409, "Wait for the active equipment trial to finish before editing its flow")
        migration_notes: list[str] = []
        try:
            profile = services._equipment_profile_registry().get(profile_id)
            normalized = normalize_equipment_skill_flow(
                profile.profile_id,
                req.flow,
                migration_notes=migration_notes,
            )
            catalog = {
                (str(item.get("skill_id") or ""), str(item.get("version") or "")): item
                for item in services._equipment_skill_registry().list()
                if isinstance(item, dict)
            }
            unavailable: list[str] = []
            for block in normalized.get("blocks", []):
                skill = block.get("skill") if isinstance(block.get("skill"), dict) else {}
                key = (str(skill.get("skill_id") or ""), str(skill.get("skill_version") or ""))
                if not key[0] and not key[1]:
                    continue
                manifest = catalog.get(key)
                if not (
                    manifest
                    and manifest.get("lifecycle") == "deployed"
                    and manifest.get("enabled") is not False
                    and str(manifest.get("target_profile") or "") == profile.profile_id
                ):
                    unavailable.append(f"{key[0]}@{key[1]}")
            if unavailable:
                raise EquipmentSkillFlowError(
                    "exact deployed Skill version is unavailable for this Profile: " + ", ".join(unavailable)
                )
            if profile.equipment_module == "qm100t":
                from agents.equipment.qm100t_cycle import check_flow
                try:
                    check_flow(normalized)
                except ValueError as exc:
                    raise EquipmentSkillFlowError(str(exc)) from exc
            with services._EQUIPMENT_AGENTIC_RUN_GUARD:
                if profile_id in services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES:
                    raise HTTPException(409, "Wait for the active equipment trial to finish before editing its flow")
                store = services._equipment_skill_flow_store()
                if req.expected_flow_digest is not None and req.expected_flow_digest != canonical_sha256(store.get(profile_id)):
                    raise HTTPException(409, "Flow changed in another editor. Reload before saving")
                store.save(profile_id, normalized)
        except EquipmentSkillFlowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return services._equipment_skill_flow_payload(profile_id, migration_notes_override=migration_notes)

    @app.get("/api/modules/equipment/equipment-skill-flow")
    async def get_runtime_equipment_skill_flow(profile_id: str = DEFAULT_UTM_PROFILE_ID) -> dict[str, object]:
        """Expose the same Equipment Skill Flow through the Runtime IDE module namespace."""
        return services._equipment_skill_flow_payload(profile_id)

    @app.put("/api/modules/equipment/equipment-skill-flow")
    async def put_runtime_equipment_skill_flow(
        req: EquipmentSkillFlowSaveRequest,
        profile_id: str = DEFAULT_UTM_PROFILE_ID,
    ) -> dict[str, object]:
        """Save the canonical flow from the Runtime IDE equipment-module editor."""
        return await put_equipment_profile_skill_flow(profile_id, req)

    @app.post("/api/equipment/profiles/{profile_id}/preflight")
    async def post_equipment_profile_preflight(profile_id: str, req: EquipmentPreflightRequest) -> dict[str, object]:
        """Run non-actuating profile readiness checks only."""
        try:
            profile = services._equipment_profile_registry().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if req.candidate_selection is not None:
            from app.research_branch_readiness import publish_candidate
            if not services.DISCONNECTED_LAB_ENABLED or req.measurement_scope is not None or req.confirm_execute:
                raise HTTPException(409, "Select a single disconnected candidate preflight")
            try:
                return publish_candidate(services.controller, req.candidate_selection, profile_id)
            except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
                raise HTTPException(409, str(exc)) from exc
        if req.measurement_scope is not None:
            from app.scientific_preflight import publish
            # publish() verifies the namespace boundary independently of the optional lab API.
            if req.confirm_execute:
                raise HTTPException(409, "Measurement preflight is disconnected and non-actuating")
            try:
                result = publish(services.controller, req.measurement_scope, profile_id, services.existing_serial_owner, services._equipment_profile_state)
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"action":"preflight", "non_actuating":True, **result}
        state = services._equipment_profile_state(profile_id)
        if profile.equipment_module == "qm100t":
            from device_bridges.windows_pyautogui.qm_collection import preflight_qm_raw_csv
            payload = services._equipment_skill_flow_payload(profile_id)
            resources = LabEquipmentAgent._preflight_skill_flow_resources(
                profile_id=profile_id, blocks=payload["flow"]["blocks"],
                registry_root=str(services.EQUIPMENT_SKILL_ROOT), memory_root=services.RUNTIME_PATHS.memory_root,
            )
            if resources.get("ok") and resources.get("bridge_id"):
                raw = await asyncio.to_thread(
                    preflight_qm_raw_csv, services._equipment_bridge_for_profile(profile_id),
                    {"bridge_id": resources["bridge_id"], "equipment_profile_id": profile_id},
                )
            else:
                raw = {"ok": False, "failure_code": "QM_WORKER_BINDING_UNAVAILABLE"}
            # QM auto-saves the exact test/sample CSV; TRAPEZIUM export glob and
            # legacy macro locators do not describe this registered Skill Flow.
            skill_ready = payload["readiness"]["ready"]
            blockers = ([] if raw.get("ok") else [raw.get("failure_code", "QM_RAW_SETTINGS_UNAVAILABLE")])
            from device_bridges.windows_pyautogui.qm_input import inspect_input
            input_status = await asyncio.to_thread(inspect_input,services._equipment_bridge_for_profile(profile_id),
                                                   resources.get("bridge_id") if resources.get("ok") else None)
            if input_status["blocked"]:
                blockers.append(input_status["failure_code"])
            if not skill_ready:
                blockers.append("EQUIPMENT_SKILL_FLOW_NOT_READY")
            state["ok"] = not blockers
            state["readiness"] = {"status":"blocked" if blockers else "ready", "blockers":blockers,
                                  "windows_input":input_status,
                                  "source":"qm_registered_skill_flow_and_auto_csv", "non_actuating":True}
        workspace_settings = state["workspace_settings"] if isinstance(state.get("workspace_settings"), dict) else {}
        state["action"] = "preflight"
        state["non_actuating"] = True
        state["vision_link_request"] = _equipment_vision_link_request(
            profile,
            runtime_mode="test",
            requested=(
                req.vision_link_enabled
                if req.vision_link_enabled is not None
                else bool(workspace_settings.get("vision_link_enabled"))
            ),
        )
        return state

    @app.get("/api/equipment/profiles/{profile_id}/agentic-run")
    async def get_equipment_profile_agentic_run(profile_id: str) -> dict[str, object]:
        """Advertise the server-authoritative runner without executing equipment."""
        try:
            profile = services._equipment_profile_registry().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        common_api = (f"/api/equipment/profiles/{profile_id}/bridge"
                      if profile_id in services._LAB_EQUIPMENT_BRIDGE.bindings or profile.equipment_module == "qm100t" else "")
        return {"ok": True, "available": True, "non_actuating": True, "profile_id": profile_id,
                "bridge_api": common_api}

    def _reset_equipment_agentic_progress(profile_id: str) -> bool:
        """Archive the latest projection so the GUI returns to an empty progress state."""
        execution_path = services.EQUIPMENT_SKILL_FLOW_RUNTIME_ROOT / f"{profile_id}.json"
        if not execution_path.exists():
            return True
        archive_root = services.EQUIPMENT_SKILL_FLOW_RUNTIME_ROOT.parent / "equipment_skill_flow_archive"
        archive_root.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        archive_path = archive_root / f"{profile_id}.{timestamp}.{uuid.uuid4().hex[:8]}.json"
        execution_path.replace(archive_path)
        return not execution_path.exists()

    @app.post("/api/equipment/profiles/{profile_id}/agentic-run")
    async def post_equipment_profile_agentic_run(
        profile_id: str,
        req: EquipmentAgenticRunRequest,
    ) -> dict[str, object]:
        """Run only the enabled registered Skill Flow through the canonical Lab Equipment Agent."""
        if not req.confirm_execute:
            raise HTTPException(status_code=422, detail="confirm_execute=true is required for live Agentic Progress")
        services._check_manual_entry("equipment.pyautogui.run", {})
        try:
            qm = services._equipment_profile_registry().get(profile_id).equipment_module == "qm100t"
            flow = services._equipment_skill_flow_store().get(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except EquipmentSkillFlowError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if flow.get("enabled") is False:
            raise HTTPException(status_code=409, detail="registered Agentic Skill Flow is disabled")

        if req.flow_digest is not None and req.flow_digest != canonical_sha256(flow):
            raise HTTPException(status_code=409, detail="Review the current equipment flow before running")

        if qm:
            from agents.equipment.qm100t_cycle import check_flow, trial_values
            try:
                check_flow(flow)
                if req.qm100t_trial is None or req.flow_digest != canonical_sha256(flow):
                    raise ValueError("Review the current QM100T trial parameters and process")
                trial_values(req.qm100t_trial.model_dump(), str(services.controller._state.experiment_id))
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

        with services._EQUIPMENT_AGENTIC_RUN_GUARD:
            if profile_id in services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES:
                raise HTTPException(status_code=409, detail="an Agentic Progress run is already active for this profile")
            cancel_event = threading.Event()
            services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES.add(profile_id)
            services._EQUIPMENT_AGENTIC_CANCEL_EVENTS[profile_id] = cancel_event
            services._EQUIPMENT_AGENTIC_RESET_PROFILES.discard(profile_id)

        try:
            state = copy.deepcopy(services.controller._state)
            retry_binding = None
            if req.qm100t_retry is not None:
                if (not qm or req.qm100t_trial is None
                        or services.controller.snapshot().get("is_running") or state.stage != Stage.IDLE
                        or state.is_paused or services.controller._planning_pending_request()
                        or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
                    raise HTTPException(409, "Explicit QM retry requires an idle, unpaused runtime")
                from agents.equipment.qm100t_retry import prepare_retry
                try:
                    retry_binding = await asyncio.to_thread(prepare_retry, services._equipment_runtime_service(),
                        services._equipment_skill_registry(), services._equipment_bridge_for_profile(profile_id),
                        req.qm100t_retry, req.qm100t_trial.model_dump(), req.flow_digest, profile_id=profile_id)
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    raise HTTPException(409, str(exc)) from exc
                # Restore only the detached standalone attempt's verified identity.
                # The controller's current session and its approvals remain untouched.
                state.run_id = retry_binding["run_id"]
                state.experiment_id = retry_binding["experiment_id"]
            elif qm:
                # Each operator-started Agentic Progress is a new instrument trial,
                # even when the parent controller session has not changed.
                from utils.ids import make_experiment_id
                state.experiment_id = make_experiment_id()
            state.mode = Mode.LIVE
            state.stage = Stage.EQUIPMENT
            state.current_experiment_spec = dict(state.current_experiment_spec or {})
            for test_flag in (
                "test_mode_autofill",
                "test_mode_llm_generated",
                "test_printer_path",
                "printer_test_path",
                "printer_bridge_mode",
                "printer_test_mode",
            ):
                state.current_experiment_spec.pop(test_flag, None)
            state.current_experiment_spec["equipment_profile_id"] = profile_id
            state.current_experiment_spec["equipment_agentic_confirm_execute"] = True
            if retry_binding is not None:
                state.current_experiment_spec["specimen_id"] = retry_binding["specimen_id"]
                state.current_experiment_spec["qm100t_retry"] = retry_binding
            if req.qm100t_trial is not None and qm:
                state.current_experiment_spec["specimen_id"] = state.experiment_id
                state.current_experiment_spec["qm100t_trial"] = {
                    "parameters": req.qm100t_trial.model_dump(), "test_no": state.experiment_id,
                    "source": "operator_entered", "confirmed": True, "flow_digest": req.flow_digest}
            def bind_qm_worker(worker: str) -> None:
                with services._EQUIPMENT_AGENTIC_RUN_GUARD:
                    if services._EQUIPMENT_AGENTIC_CANCEL_EVENTS.get(profile_id) is not cancel_event or cancel_event.is_set():
                        raise ValueError("QM run cancelled before worker binding")
                    services._EQUIPMENT_AGENTIC_QM_WORKERS[profile_id] = worker

            cell, entry = services._check_manual_entry("equipment.pyautogui.run", {}, reserve=True)
            result = await LabEquipmentAgent()._run_equipment_skill_flow(
                state,
                services.controller._deps.agent_context,
                flow,
                cancel_requested=cancel_event.is_set,
                **({"bind_qm_worker": bind_qm_worker} if qm else {}),
                require_entry_handoff=False,
            )
            cell.record_manual(entry, {**result.data, "ok": result.success}, synchronous=True)
            payload = {"ok": bool(result.success), "summary": result.summary, "data": result.data,
                       "execution_scope": {"run_id": state.run_id, "experiment_id": state.experiment_id,
                                           "specimen_id": state.current_experiment_spec.get("specimen_id")}}
            await services.controller.emit_workspace_result(
                workspace="equipment",
                tool="equipment_agent.run_registered_skill_flow",
                result=payload,
                stage=Stage.EQUIPMENT,
                module_id="equipment",
                agent="equipment_agent",
                workflow="registered_agentic_progress_run",
                node_event=True,
            )
            return payload
        finally:
            with services._EQUIPMENT_AGENTIC_RUN_GUARD:
                services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES.discard(profile_id)
                services._EQUIPMENT_AGENTIC_CANCEL_EVENTS.pop(profile_id, None)
                services._EQUIPMENT_AGENTIC_QM_WORKERS.pop(profile_id, None)
                services._EQUIPMENT_AGENTIC_RESET_PROFILES.discard(profile_id)
            services._reset_equipment_agentic_progress(profile_id)

    @app.post("/api/equipment/profiles/{profile_id}/agentic-run/cancel")
    async def post_equipment_profile_agentic_run_cancel(profile_id: str) -> dict[str, object]:
        """Stop the active UTM action, cancel future Skill dispatch, and reset progress."""
        try:
            qm = services._equipment_profile_registry().get(profile_id).equipment_module == "qm100t"
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        with services._EQUIPMENT_AGENTIC_RUN_GUARD:
            event = services._EQUIPMENT_AGENTIC_CANCEL_EVENTS.get(profile_id)
            stop_worker = services._EQUIPMENT_AGENTIC_QM_WORKERS.get(profile_id, "")
            reset_pending = profile_id in services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES
            if event is not None:
                event.set()
            if reset_pending:
                services._EQUIPMENT_AGENTIC_RESET_PROFILES.add(profile_id)
        physical_stop: dict[str, object] = {}
        if reset_pending and ((not qm and profile_id == DEFAULT_UTM_PROFILE_ID) or (qm and stop_worker)):
            qm_stop_version = "0.5.2"
            if qm:
                from agents.equipment.qm100t_cycle import stop_version_for_step
                projection = services._equipment_skill_flow_payload(profile_id).get("execution", {})
                qm_stop_version = stop_version_for_step(projection.get("active_block"))
            specimen_id = str(
                services.controller._state.current_experiment_spec.get("specimen_id")
                or "specimen-stop"
            )
            physical_stop = await asyncio.to_thread(
                services._equipment_bridge_for_profile(profile_id).run,
                {
                    "runtime_mode": "live",
                    "force_live_bridge": True,
                    "confirm_setup_gui_execute": True,
                    "sequence_id": f"agentic-stop-{profile_id}",
                    "run_id": services.controller._state.run_id,
                    "specimen_id": specimen_id,
                    "program_id": (f"qm100t_stop_{qm_stop_version.replace('.', '_')}_segment_001" if qm else "utm_stop_or_abort_v1"),
                    "confirm_execute": True,
                    "bridge_id": stop_worker,
                    "command": "Stop active Agentic UTM run",
                    "require_screen_assertions": False,
                    "simulate_utm_protocol": False,
                },
            )
        progress_reset = services._reset_equipment_agentic_progress(profile_id)
        stop_failed = bool(physical_stop) and physical_stop.get("ok") is not True
        return {
            "ok": not stop_failed,
            "profile_id": profile_id,
            "cancel_requested": event is not None,
            "progress_reset": progress_reset,
            "reset_pending": reset_pending,
            "physical_stop": physical_stop,
            "status": "stop_failed" if stop_failed else "idle",
        }

    return (
        create_equipment_profile,
        _equipment_profile_metadata,
        _store_equipment_profile_evidence,
        put_equipment_profile_skill_flow,
        post_equipment_profile_preflight,
        get_equipment_profile_agentic_run,
        _reset_equipment_agentic_progress,
        post_equipment_profile_agentic_run,
        post_equipment_profile_agentic_run_cancel,
    )
