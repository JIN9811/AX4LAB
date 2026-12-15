"""Plc: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from app.routes.plc_access import PLCConfigRequest, PLCVirtualInputRequest
from app.routes.credentials import _write_workspace_settings


def install_plc(app: FastAPI, services):
    @app.get("/plc", response_class=HTMLResponse)
    async def plc_gui(request: Request) -> HTMLResponse:
        """Serve the dedicated PLC device workspace shell."""
        return services.templates.TemplateResponse(
            request=request,
            name="plc.html",
            context={"title": "PLC Device Workspace"},
        )

    @app.get("/api/plc/config")
    async def plc_config() -> dict[str, object]:
        """Return the editable PLC configuration without runtime history."""
        return services._plc_config()

    @app.post("/api/plc/config", response_model=None)
    async def save_plc_config(request: PLCConfigRequest) -> dict[str, object] | JSONResponse:
        """Persist validated settings only while the physical connection is offline."""
        service = services._plc_bridge_service()
        lifecycle_failure = services._plc_lifecycle_failure("config")
        if lifecycle_failure is not None:
            failure_code, message = lifecycle_failure
            return JSONResponse(
                status_code=409,
                content=services._plc_mutation_payload(
                    ok=False,
                    failure_code=failure_code,
                    message=message,
                    step_trace=[{"step": "CONFIG_GATE", "status": "blocked"}],
                ),
            )

        saved = request.model_dump()
        _write_workspace_settings(services.PLC_CONFIG_MEMORY_PATH, saved)
        service._host = request.host
        service._port = request.port
        service._poll_interval_s = request.poll_interval_s
        service._stale_after_s = request.stale_after_s
        service._handshake_timeout_s = request.handshake_timeout_s
        return services._plc_mutation_payload(
            ok=True,
            message="PLC configuration saved.",
            step_trace=[{"step": "CONFIG_VALIDATE_AND_SAVE", "status": "ok"}],
        )

    @app.get("/api/plc/status")
    async def plc_status() -> dict[str, object]:
        """Return cached PLC state without waiting for physical I/O."""
        return services._plc_status()

    @app.post("/api/plc/connect")
    async def connect_plc() -> dict[str, object]:
        """Start the sole background monitor without blocking on connection I/O."""
        started = await services._plc_bridge_service().start()
        return services._plc_mutation_payload(
            ok=True,
            message="PLC monitoring started." if started else "PLC monitoring is already running.",
            step_trace=[{"step": "MONITOR_START", "status": "ok"}],
        )

    @app.post("/api/plc/disconnect", response_model=None)
    async def disconnect_plc() -> dict[str, object] | JSONResponse:
        """Stop monitoring and disconnect the configured transport."""
        lifecycle_failure = services._plc_lifecycle_failure("disconnect")
        if lifecycle_failure is not None:
            failure_code, message = lifecycle_failure
            return JSONResponse(
                status_code=409,
                content=services._plc_mutation_payload(
                    ok=False,
                    failure_code=failure_code,
                    message=message,
                    step_trace=[{"step": "DISCONNECT_GATE", "status": "blocked"}],
                ),
            )
        await services._plc_bridge_service().shutdown()
        return services._plc_mutation_payload(
            ok=True,
            message="PLC monitoring stopped.",
            step_trace=[{"step": "MONITOR_SHUTDOWN", "status": "ok"}],
        )

    @app.post("/api/plc/preflight", response_model=None)
    async def preflight_plc() -> dict[str, object] | JSONResponse:
        """Read and validate the bounded register contract without actuation."""
        service = services._plc_bridge_service()
        try:
            result = await service.preflight()
        except Exception as exc:
            await service.mark_disconnected(str(exc))
            return services._plc_mutation_payload(
                ok=False,
                failure_code="PLC_CONNECT_FAILED",
                message=str(exc),
                step_trace=[{"step": "PREFLIGHT_CONNECT_AND_READ", "status": "failed"}],
            )
        payload = services._plc_mutation_payload(
            ok=bool(result["ok"]),
            failure_code=str(result["failure_code"]) if result["failure_code"] else None,
            message=(
                "PLC preflight passed."
                if result["ok"]
                else str(result.get("message") or "PLC preflight failed.")
            ),
            step_trace=[
                {
                    "step": (
                        "PREFLIGHT_HANDSHAKE_GATE"
                        if result.get("failure_code") == "PLC_PREFLIGHT_HANDSHAKE_ACTIVE"
                        else "PREFLIGHT_CONNECT_AND_READ"
                    ),
                    "status": "ok" if result["ok"] else "blocked",
                }
            ],
        )
        if result.get("failure_code") == "PLC_PREFLIGHT_HANDSHAKE_ACTIVE":
            return JSONResponse(status_code=409, content=payload)
        return payload

    @app.get("/api/plc/events")
    async def plc_events() -> dict[str, object]:
        """Return the service's bounded in-memory event history."""
        events = services._plc_bridge_service().events()
        return {"events": events, "count": len(events)}

    @app.post("/api/plc/virtual/input", response_model=None)
    async def set_virtual_plc_input(
        request: PLCVirtualInputRequest,
    ) -> dict[str, object] | JSONResponse:
        """Apply a named pushbutton action only to an explicit virtual transport."""
        service = services._plc_bridge_service()
        action = {
            "estop": service.virtual_estop,
            "resume": service.virtual_resume,
            "reset": service.virtual_reset,
        }[request.action]
        try:
            await action()
        except RuntimeError:
            return JSONResponse(
                status_code=409,
                content=services._plc_mutation_payload(
                    ok=False,
                    failure_code="PLC_VIRTUAL_INPUT_UNAVAILABLE",
                    message="Virtual PLC input is unavailable for the configured live transport.",
                    step_trace=[{"step": "VIRTUAL_TRANSPORT_GATE", "status": "blocked"}],
                ),
            )
        return services._plc_mutation_payload(
            ok=True,
            message=f"Virtual PLC {request.action} input applied.",
            step_trace=[{"step": "VIRTUAL_INPUT", "status": "ok", "action": request.action}],
        )
