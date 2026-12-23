"""Windows bridge: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from device_bridges.windows_pyautogui_bridge import discover_windows_pyautogui_bridges
from orchestrator.state import Stage
from app.equipment_requests import (
    WindowsBridgeDiscoverRequest,
    WindowsBridgeConnectRequest,
    WindowsBridgePairRequest,
    WindowsBridgeCandidateRequest,
    WindowsBridgeRunProgramRequest,
    WindowsBridgeScreenshotRequest,
    WindowsBridgeUtmProfileRequest,
    WindowsBridgeLocatorCaptureRequest,
)
from app.lerobot_requests import LeRobotConfigRequest
from app.routes.utm_readiness import (
    _windows_bridge_request_log_from_bridge,
    _windows_utm_readiness_from_bridge,
)
from app.routes.utm_preflight import _windows_utm_live_preflight_from_bridge


def install_windows_bridge(app: FastAPI, services):
    @app.get("/api/equipment/windows/local-bridge/status")
    async def get_local_pyautogui_bridge_status() -> dict[str, object]:
        """Return the AX4LAB-owned localhost PyAutoGUI bridge process state."""
        status = services._local_pyautogui_bridge_supervisor().status()
        status["connection"] = services._equipment_bridge().connection_status()
        return status

    @app.post("/api/equipment/windows/local-bridge/start")
    async def post_local_pyautogui_bridge_start() -> dict[str, object]:
        """Start the localhost bridge and register it as a standby candidate."""
        supervisor = services._local_pyautogui_bridge_supervisor()
        status = supervisor.start()
        candidate = supervisor.ensure_candidate(services._equipment_bridge(), select=False) if status.get("running") else {}
        return {**status, "candidate": candidate}

    @app.post("/api/equipment/windows/local-bridge/stop")
    async def post_local_pyautogui_bridge_stop() -> dict[str, object]:
        """Stop only the localhost bridge process owned by AX4LAB."""
        status = services._local_pyautogui_bridge_supervisor().stop()
        status["connection"] = services._equipment_bridge().connection_status()
        return status

    @app.post("/api/equipment/windows/local-bridge/select")
    async def post_local_pyautogui_bridge_select() -> dict[str, object]:
        """Select the localhost bridge only after live health is ready."""
        supervisor = services._local_pyautogui_bridge_supervisor()
        status = supervisor.status()
        if not status.get("running") or not status.get("healthy"):
            raise HTTPException(
                status_code=409,
                detail={
                    "ok": False,
                    "status": "blocked",
                    "failure_code": "LOCAL_PYAUTOGUI_NOT_READY",
                    "message": "Start the local bridge and resolve its desktop-control health before selecting it.",
                },
            )
        candidate = supervisor.ensure_candidate(services._equipment_bridge(), select=True)
        return {**status, "candidate": candidate}

    @app.post("/api/equipment/windows/discover")
    async def post_windows_equipment_discover(req: WindowsBridgeDiscoverRequest) -> dict[str, object]:
        """Scan the current network for Windows PyAutoGUI bridge hosts."""
        bridge = services._equipment_bridge()
        return await discover_windows_pyautogui_bridges(
            bridge.config,
            subnet=req.subnet,
            port=req.port,
            token=req.token,
            timeout_sec=req.timeout_sec,
            max_hosts=req.max_hosts,
        )

    @app.post("/api/equipment/windows/connect")
    async def post_windows_equipment_connect(req: WindowsBridgeConnectRequest) -> dict[str, object]:
        """Persist a token-verified Windows PyAutoGUI bridge candidate."""
        bridge = services._equipment_bridge()
        return bridge.save_connection(req.model_dump())

    @app.post("/api/equipment/windows/pair")
    async def post_windows_equipment_pair(req: WindowsBridgePairRequest) -> dict[str, object]:
        """Exchange a four-digit worker code and persist only the returned internal key."""
        bridge = services._equipment_bridge()
        return bridge.pair_connection(req.model_dump())

    @app.post("/api/equipment/windows/select")
    async def post_windows_equipment_select(req: WindowsBridgeCandidateRequest) -> dict[str, object]:
        """Quick-select a saved Windows PyAutoGUI bridge candidate."""
        bridge = services._equipment_bridge()
        return bridge.select_candidate(req.model_dump())

    @app.post("/api/equipment/windows/delete")
    async def post_windows_equipment_delete(req: WindowsBridgeCandidateRequest) -> dict[str, object]:
        """Delete a saved Windows PyAutoGUI bridge candidate."""
        bridge = services._equipment_bridge()
        return bridge.delete_candidate(req.model_dump())

    @app.get("/api/equipment/windows/workers/{candidate_alias}/update")
    async def get_windows_worker_update(candidate_alias: str) -> dict[str, object]:
        """Return the version and update readiness of one Saved Worker."""
        return services._equipment_bridge().worker_update_status({"candidate_alias": candidate_alias})

    @app.post("/api/equipment/windows/workers/{candidate_alias}/update")
    async def post_windows_worker_update(candidate_alias: str) -> dict[str, object]:
        """Stage, verify, and restart one explicitly selected Saved Worker."""
        return services._equipment_bridge().update_worker({"candidate_alias": candidate_alias})

    @app.post("/api/equipment/windows/workers/{candidate_alias}/rollback")
    async def post_windows_worker_rollback(candidate_alias: str) -> dict[str, object]:
        """Restore the most recent verified backup on one Saved Worker."""
        return services._equipment_bridge().rollback_worker({"candidate_alias": candidate_alias})

    @app.post("/api/equipment/windows/test")
    async def post_windows_equipment_test() -> dict[str, object]:
        """Test the selected Windows PyAutoGUI bridge with live /health and /programs."""
        bridge = services._equipment_bridge()
        health = bridge.health({"runtime_mode": "live", "force_live_bridge": True})
        programs = bridge.list_programs({"runtime_mode": "live", "force_live_bridge": True}) if health.get("ok") else {}
        result = {"ok": bool(health.get("ok")), "health": health, "programs": programs}
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.health",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_bridge_test",
        )
        return result

    @app.get("/api/equipment/windows/utm-profile")
    async def get_windows_equipment_utm_profile() -> dict[str, object]:
        """Return the persisted UTM protocol profile merged into autonomous Equipment runs."""
        bridge = services._equipment_bridge()
        return bridge.utm_profile_status()

    @app.post("/api/equipment/windows/utm-profile")
    async def post_windows_equipment_utm_profile(req: WindowsBridgeUtmProfileRequest) -> dict[str, object]:
        """Persist UTM protocol calibration settings for GUI, CUI, and agent-loop reuse."""
        bridge = services._equipment_bridge()
        result = bridge.save_utm_profile(req.model_dump())
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.save_utm_profile",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_profile",
            node_event=True,
        )
        return result

    @app.post("/api/equipment/windows/run-program")
    async def post_windows_equipment_run_program(req: WindowsBridgeRunProgramRequest) -> dict[str, object]:
        """Run an explicit setup-GUI macro test such as program1."""
        from device_bridges.windows_pyautogui.program_request import program_payload

        if not req.confirm_execute:
            raise HTTPException(status_code=400, detail="confirm_execute=true is required for setup GUI macro tests")
        bridge = services._equipment_bridge()
        specimen_result = services.controller._state.run_metadata.get("specimen_result") if isinstance(services.controller._state.run_metadata.get("specimen_result"), dict) else {}
        setup_specimen_id = str(
            specimen_result.get("specimen_id")
            or services.controller._state.current_experiment_spec.get("specimen_id")
            or "specimen-test"
        )
        payload = program_payload(req, services.controller._state.run_id, setup_specimen_id)
        is_utm_program = str(req.program_id or "").startswith("utm_")
        is_utm_recovery_program = str(req.program_id or "") == "utm_stop_or_abort_v1"
        if is_utm_program and not is_utm_recovery_program:
            readiness = _windows_utm_readiness_from_bridge(bridge, runtime_overrides=payload)
            required_gate = "ready_for_setup_test" if req.simulate_utm_protocol else "ready_for_autonomous_profile"
            if not bool(readiness.get(required_gate)):
                blockers = [str(item) for item in readiness.get("blockers", []) if str(item or "").strip()]
                warnings = [str(item) for item in readiness.get("warnings", []) if str(item or "").strip()]
                gate_blocker = "UTM_AUTONOMOUS_PROFILE_NOT_READY" if required_gate == "ready_for_autonomous_profile" else "UTM_SETUP_PROFILE_NOT_READY"
                if gate_blocker not in blockers:
                    blockers.append(gate_blocker)
                result = {
                    "ok": False,
                    "tool": "equipment.pyautogui.run",
                    "status": "blocked",
                    "bridge": "windows_pyautogui",
                    "program_id": req.program_id,
                    "sequence_id": payload["sequence_id"],
                    "failure_code": "UTM_PRE_EXECUTION_READINESS_BLOCKED",
                    "message": "UTM execution was blocked before contacting /execute because readiness gates are incomplete.",
                    "non_actuating": True,
                    "bridge_not_called": True,
                    "required_gate": required_gate,
                    "readiness": readiness,
                    "blockers": blockers,
                    "warnings": warnings,
                    "step_trace": [
                        {"step": "READINESS_PRECHECK", "status": "blocked", "detail": ", ".join(blockers) or required_gate},
                    ],
                }
                services._store_equipment_profile_evidence("last_windows_equipment_run_result", result)
                services._store_equipment_profile_evidence("last_windows_utm_protocol_result", result)
                await services.controller.emit_workspace_result(
                    workspace="equipment",
                    tool="equipment.pyautogui.run",
                    result=result,
                    stage=Stage.EQUIPMENT,
                    module_id="equipment",
                    agent="equipment_agent",
                    workflow="windows_run_program_precheck_blocked",
                    node_event=True,
                )
                return result
            if not req.simulate_utm_protocol:
                preflight = _windows_utm_live_preflight_from_bridge(
                    bridge,
                    include_locators=True,
                    include_screenshot=False,
                    include_request_log=True,
                    runtime_overrides=payload,
                )
                services._store_equipment_profile_evidence("last_windows_live_preflight_result", preflight)
                if not bool(preflight.get("ready_for_autonomous_profile")):
                    blockers = [str(item) for item in preflight.get("blockers", []) if str(item or "").strip()]
                    warnings = [str(item) for item in preflight.get("warnings", []) if str(item or "").strip()]
                    if "UTM_LIVE_PREFLIGHT_NOT_READY" not in blockers:
                        blockers.append("UTM_LIVE_PREFLIGHT_NOT_READY")
                    result = {
                        "ok": False,
                        "tool": "equipment.pyautogui.run",
                        "status": "blocked",
                        "bridge": "windows_pyautogui",
                        "program_id": req.program_id,
                        "sequence_id": payload["sequence_id"],
                        "failure_code": "UTM_LIVE_PREFLIGHT_BLOCKED",
                        "message": "UTM execution was blocked before /execute because live preflight gates are incomplete.",
                        "non_actuating": True,
                        "bridge_not_called": True,
                        "required_gate": "live_preflight.ready_for_autonomous_profile",
                        "readiness": readiness,
                        "preflight": preflight,
                        "blockers": blockers,
                        "warnings": warnings,
                        "step_trace": [
                            {"step": "READINESS_PRECHECK", "status": "ok", "detail": required_gate},
                            {"step": "LIVE_PREFLIGHT", "status": "blocked", "detail": ", ".join(blockers) or "live_preflight"},
                        ],
                    }
                    services._store_equipment_profile_evidence("last_windows_equipment_run_result", result)
                    services._store_equipment_profile_evidence("last_windows_utm_protocol_result", result)
                    await services.controller.emit_workspace_result(
                        workspace="equipment",
                        tool="equipment.pyautogui.run",
                        result=result,
                        stage=Stage.EQUIPMENT,
                        module_id="equipment",
                        agent="equipment_agent",
                        workflow="windows_run_program_live_preflight_blocked",
                        node_event=True,
                    )
                    return result
        if is_utm_program and not is_utm_recovery_program:
            bridge.dispatch_store = services._equipment_runtime_service()
        result = bridge.run(payload) if is_utm_recovery_program else services._manual_windows_run(bridge, payload)
        if is_utm_program:
            request_log_after_execute = _windows_bridge_request_log_from_bridge(bridge, runtime_mode="live", confirm_live=True)
            result["request_audit_log"] = request_log_after_execute
            for key in (
                "request_log",
                "event_count",
                "recent_paths",
                "execute_event_seen",
                "execute_event_count",
                "execute_payload_event_count",
                "execute_result_event_count",
                "execute_run_ids",
                "execute_sequence_ids",
                "execute_specimen_ids",
                "execute_program_ids",
                "last_execute_context",
                "last_execute_at",
            ):
                if key in request_log_after_execute and key not in result:
                    result[key] = request_log_after_execute[key]
            if is_utm_recovery_program:
                result["recovery_macro"] = True
                result["pre_execution_readiness"] = {
                    "ok": True,
                    "status": "bypassed_for_recovery_macro",
                    "non_actuating": False,
                    "reason": "utm_stop_or_abort_v1 must remain callable even when UTM setup locators are incomplete.",
                }
            else:
                result["pre_execution_readiness"] = readiness
                if not req.simulate_utm_protocol:
                    result["pre_execution_preflight"] = services._equipment_profile_metadata().get("last_windows_live_preflight_result", {})
        services._store_equipment_profile_evidence("last_windows_equipment_run_result", result)
        if str(result.get("program_id") or req.program_id or "").startswith("utm_"):
            services._store_equipment_profile_evidence("last_windows_utm_protocol_result", result)
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.run",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_utm_recovery_macro" if is_utm_recovery_program else "windows_run_program",
            node_event=True,
        )
        return result

    @app.get("/api/equipment/windows/locators")
    async def get_windows_equipment_locators() -> dict[str, object]:
        """List Windows-side locator images captured for equipment protocols."""
        bridge = services._equipment_bridge()
        return bridge.list_locators({"runtime_mode": "live", "force_live_bridge": True})

    @app.post("/api/equipment/windows/screenshot")
    async def post_windows_equipment_screenshot(req: WindowsBridgeScreenshotRequest) -> dict[str, object]:
        """Capture a full Windows bridge screenshot for UTM UI calibration."""
        if not req.confirm_capture:
            raise HTTPException(status_code=400, detail="confirm_capture=true is required for Windows screenshot capture")
        bridge = services._equipment_bridge()
        result = bridge.screenshot(
            {
                "runtime_mode": "live",
                "force_live_bridge": True,
                "run_id": req.run_id or "locator-calibration",
                "checkpoint": req.checkpoint or "manual",
            }
        )
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.screenshot",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_locator_calibration",
            node_event=True,
        )
        return result

    @app.post("/api/equipment/windows/capture-locator")
    async def post_windows_equipment_capture_locator(req: WindowsBridgeLocatorCaptureRequest) -> dict[str, object]:
        """Capture a selected Windows screen region as an image locator for UTM protocol assertions."""
        if not req.confirm_capture:
            raise HTTPException(status_code=400, detail="confirm_capture=true is required for locator capture")
        bridge = services._equipment_bridge()
        result = bridge.capture_locator(
            {
                "runtime_mode": "live",
                "force_live_bridge": True,
                "confirm_setup_gui_execute": True,
                "program_id": req.program_id,
                "name": req.name,
                "target": req.name,
                "region": req.region,
                "confidence": req.confidence,
            }
        )
        await services.controller.emit_workspace_result(
            workspace="equipment",
            tool="equipment.pyautogui.capture_locator",
            result=result,
            stage=Stage.EQUIPMENT,
            module_id="equipment",
            agent="equipment_agent",
            workflow="windows_locator_calibration",
            node_event=True,
        )
        return result

    @app.get("/api/lerobot/config")
    async def get_lerobot_config() -> dict[str, object]:
        """Return LeRobot profile/session configuration for all GUI windows."""
        return services._lerobot_bridge().config_status()

    @app.post("/api/lerobot/config")
    async def post_lerobot_config(req: LeRobotConfigRequest) -> dict[str, object]:
        """Select the active LeRobot robot profile."""
        return services._lerobot_bridge().configure(req.model_dump())

    @app.get("/api/lerobot/sessions")
    async def get_lerobot_sessions() -> dict[str, object]:
        """Return recent LeRobot sessions across the backend-owned bridge."""
        sessions: list[dict[str, object]] = []
        seen: set[str] = set()
        for bridge in (services._lerobot_bridge(), services._registered_lerobot_bridge()):
            if bridge is None:
                continue
            for session in bridge.sessions_recent():
                session_id = str(session.get("session_id") or "")
                if session_id and session_id in seen:
                    continue
                if session_id:
                    seen.add(session_id)
                sessions.append(session)
        return {"ok": True, "sessions": sessions}
