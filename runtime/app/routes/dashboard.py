"""Dashboard: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from app.settings_lab import TEST_MODE_LOCK, register_test_mode
from utils.test_mode_execution_profiles import (
    TestModeExecutionProfileConflictError,
    TestModeExecutionProfileStore,
    TestModeExecutionProfileValidationError,
)
from utils.operator_teleop_handoff import OperatorTeleopHandoffError
from app.runtime_requests import (
    TestModeExecutionProfileSaveRequest,
    TestModeExecutionProfileResetRequest,
    OperatorTeleopHandoffConfirmRequest,
)


def install_dashboard(app: FastAPI, services):
    def _test_mode_execution_profile_store() -> TestModeExecutionProfileStore:
        """Build the profile store from the current configured path for test isolation."""
        return TestModeExecutionProfileStore(services.TEST_MODE_EXECUTION_PROFILES_PATH)

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        """Serve main web dashboard."""
        return services.templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"title": "AX4LAB Dashboard"},
        )

    @app.get('/llm-connections', response_class=HTMLResponse)
    async def llm_connections_gui(request: Request) -> HTMLResponse:
        return services.templates.TemplateResponse(request=request, name='llm_connections.html',
                                          context={'title': 'AX4LAB · LLM Connections'})

    @app.get("/test-mode-settings", response_class=HTMLResponse)
    async def test_mode_settings_gui(request: Request) -> HTMLResponse:
        """Serve the persistent test-mode execution-profile editor."""
        return services.templates.TemplateResponse(
            request=request,
            name="test_mode_settings.html",
            context={"title": "Test Mode Settings"},
        )

    @app.get("/api/test-mode-execution-profiles")
    async def get_test_mode_execution_profiles() -> dict[str, Any]:
        """Return the complete revisioned test-mode profile document."""
        return _test_mode_execution_profile_store().snapshot()

    @app.put("/api/test-mode-execution-profiles/{profile_id}")
    async def put_test_mode_execution_profile(
        profile_id: str,
        request: TestModeExecutionProfileSaveRequest,
    ) -> dict[str, Any]:
        """Validate and atomically replace one complete test-mode profile."""
        try:
            with TEST_MODE_LOCK:
                return _test_mode_execution_profile_store().save_profile(
                    profile_id,
                    request.profile,
                    expected_revision=request.expected_revision,
                    total_cycles=request.total_cycles,
                )
        except TestModeExecutionProfileConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except TestModeExecutionProfileValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    register_test_mode(app, _test_mode_execution_profile_store)

    @app.post("/api/test-mode-execution-profiles/reset")
    async def reset_test_mode_execution_profiles(
        request: TestModeExecutionProfileResetRequest,
    ) -> dict[str, Any]:
        """Restore one or all built-in test-mode profiles."""
        try:
            with TEST_MODE_LOCK:
                return _test_mode_execution_profile_store().reset(
                    request.profile_id,
                    expected_revision=request.expected_revision,
                )
        except TestModeExecutionProfileConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except TestModeExecutionProfileValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/planning/runs/{run_id}/teleop-handoff")
    async def get_operator_teleop_handoff(run_id: str, handoff_token: str) -> dict[str, Any]:
        """Return a token-bounded pending handoff to the Manipulation Bridge popup."""
        try:
            return services.controller.teleop_handoff_status(run_id=run_id, handoff_token=handoff_token)
        except OperatorTeleopHandoffError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/planning/runs/{run_id}/teleop-handoff/confirm")
    async def confirm_operator_teleop_handoff(
        run_id: str,
        request: OperatorTeleopHandoffConfirmRequest,
    ) -> dict[str, Any]:
        """Confirm transfer only after the existing LeRobot status proves resource release."""
        try:
            handoff = services.controller.teleop_handoff_status(
                run_id=run_id,
                handoff_token=request.handoff_token,
            )
        except OperatorTeleopHandoffError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if str(handoff.get("teleop_session_id") or "") != request.teleop_session_id:
            raise HTTPException(status_code=409, detail="TELEOP_SESSION_MISMATCH")
        status = services._lerobot_bridge().teleoperate_status(
            {
                "mode": "live",
                "runtime_mode": "live",
                "session_id": request.teleop_session_id,
            }
        )
        if str(status.get("session_id") or "") != request.teleop_session_id:
            raise HTTPException(status_code=409, detail="TELEOP_SESSION_MISMATCH")
        try:
            result = services.controller.confirm_teleop_handoff(
                run_id=run_id,
                handoff_token=request.handoff_token,
                teleop_session_id=request.teleop_session_id,
                teleop_evidence=status,
                confirmed_by=request.confirmed_by,
            )
        except OperatorTeleopHandoffError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await services.controller.emit_runtime_event(
            event_type="operator_teleop_handoff_confirmed",
            message="Operator teleop transfer confirmed; UTM Vision verification is next.",
            payload={
                "run_id": run_id,
                "cycle_index": result.get("cycle_index"),
                "specimen_id": result.get("specimen_id"),
                "candidate_id": result.get("candidate_id"),
                "teleop_session_id": request.teleop_session_id,
                "status": result.get("status"),
            },
            level="INFO",
            run_id=run_id,
        )
        return result

    @app.get("/lerobot", response_class=HTMLResponse)
    async def lerobot_gui(request: Request) -> HTMLResponse:
        """Serve LeRobot / ROBOTIS teleoperation, recording, and rollout GUI."""
        return services.templates.TemplateResponse(
            request=request,
            name="lerobot.html",
            context={
                "title": "Manipulation Bridge",
                "b601_console_url": "/manipulation/tasks",
                "isaac_resources": services._lerobot_bridge().isaac_resource_defaults(),
                "trace_run": services._current_run_id() if services.DISCONNECTED_LAB_ENABLED else None,
            },
        )

    return confirm_operator_teleop_handoff
