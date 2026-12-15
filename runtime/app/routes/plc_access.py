"""Plc access: AX4LAB web interface."""

from __future__ import annotations

import yaml
from typing import Literal
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator
from device_bridges.plc_bridge import PLCBridge, PymcProtocolTransport
from utils.plc_bridge_service import PLCBridgeService
from app.routes.credentials import _read_workspace_settings


class PLCConfigRequest(BaseModel):
    """Editable, non-secret PLC connection settings."""

    transport: Literal["pymcprotocol_type3e"] = "pymcprotocol_type3e"
    host: str = Field(default="192.168.50.90", min_length=1, max_length=253)
    port: int = Field(default=4999, ge=1, le=65535)
    poll_interval_s: float = Field(default=0.2, ge=0.05, le=5.0)
    stale_after_s: float = Field(default=1.0, ge=0.1, le=60.0)
    handshake_timeout_s: float = Field(default=5.0, ge=1.0, le=60.0)
    runtime_environment: Literal["plc"] = "plc"

    @model_validator(mode="after")
    def validate_runtime_contract(self) -> "PLCConfigRequest":
        if self.stale_after_s < 2 * self.poll_interval_s:
            raise ValueError("stale_after_s must be at least 2 * poll_interval_s")
        return self


class PLCVirtualInputRequest(BaseModel):
    """Explicit test-transport input, never an arbitrary register write."""

    action: Literal["estop", "resume", "reset"]


def bind_plc_access(services):
    def _plc_config() -> dict[str, object]:
        tracked = yaml.safe_load(services.PLC_CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(tracked, dict):
            raise RuntimeError("PLC config must be a mapping")
        saved = _read_workspace_settings(services.PLC_CONFIG_MEMORY_PATH)
        editable = {
            key: saved.get(key, tracked.get(key))
            for key in PLCConfigRequest.model_fields
        }
        validated = PLCConfigRequest.model_validate(editable).model_dump()
        return {
            "schema": "plc_bridge_config.v1",
            **validated,
            "registers": {
                "command": "D100",
                "estop": "D101",
                "recovery_ack": "D102",
            },
        }

    def _plc_bridge_service() -> PLCBridgeService:
        """Return the sole process-owned PLC service, constructing it lazily."""

        if services._PLC_BRIDGE_SERVICE is not None:
            return services._PLC_BRIDGE_SERVICE

        config = _plc_config()
        services._PLC_BRIDGE_SERVICE = PLCBridgeService(
            PLCBridge(PymcProtocolTransport()),
            services.controller,
            host=str(config["host"]),
            port=int(config["port"]),
            poll_interval_s=float(config["poll_interval_s"]),
            stale_after_s=float(config["stale_after_s"]),
            handshake_timeout_s=float(config["handshake_timeout_s"]),
            fast_stop_callback=services.controller.request_plc_fast_stop,
            state_path=services.PLC_TRANSACTION_STATE_PATH,
        )
        return services._PLC_BRIDGE_SERVICE

    def _plc_status() -> dict[str, object]:
        status = _plc_bridge_service().status()
        status["legacy_controls_available"] = "plc_pb2" not in status["active_estop_sources"]
        return status

    def _plc_mutation_payload(
        *,
        ok: bool,
        message: str,
        failure_code: str | None = None,
        step_trace: list[dict[str, object]] | None = None,
    ) -> dict[str, object]:
        snapshot = _plc_status()
        transaction = snapshot.get("transaction")
        transaction_id = transaction.get("transaction_id") if isinstance(transaction, dict) else None
        return {
            "ok": ok,
            "status": snapshot["safety_state"],
            "failure_code": failure_code if failure_code is not None else snapshot["failure_code"],
            "message": message,
            "transaction_id": transaction_id,
            "register_snapshot": snapshot["register_snapshot"],
            "connection_state": snapshot["connection_state"],
            "step_trace": step_trace or [],
        }

    def _plc_lifecycle_failure(operation: Literal["config", "disconnect"]) -> tuple[str, str] | None:
        """Return the fail-closed lifecycle gate for a PLC service mutation."""
        controller_snapshot = services.controller.snapshot()
        if bool(controller_snapshot.get("is_running")):
            return (
                f"PLC_{operation.upper()}_ACTIVE_RUN",
                "PLC lifecycle changes are blocked while a runtime is active.",
            )

        service_status = _plc_bridge_service().status()
        if bool(service_status.get("active_handshake")):
            return (
                f"PLC_{operation.upper()}_HANDSHAKE_ACTIVE",
                "PLC lifecycle changes are blocked during a recovery handshake.",
            )
        if operation == "config" and service_status.get("monitor_state") == "running":
            return (
                "PLC_CONFIG_MONITOR_RUNNING",
                "Stop the PLC monitor before changing its configuration.",
            )
        if operation == "config" and service_status.get("connection_state") != "offline":
            return (
                "PLC_CONFIG_REQUIRES_DISCONNECT",
                "Disconnect the PLC before changing its configuration.",
            )
        return None

    async def _gui_emergency_stop(route_family: str) -> dict[str, object]:
        """Latch a mouse-originated E-STOP without asserting the physical PLC input."""
        details: dict[str, object] = {"route_family": route_family}
        result = await services.controller.emergency_stop(source="gui_estop", details=details)
        if result.get("ok") is not True:
            return result
        return {
            **result,
            "plc_sync_ok": True,
            "plc_sync_skipped": True,
            "plc_sync_failure_code": None,
            "plc_sync_message": "GUI E-STOP is controller-local; PLC D101 was not written.",
        }

    async def _gui_emergency_recovery(
        command: Literal["resume", "reset"],
    ) -> dict[str, object] | JSONResponse:
        """Use the single PLC service gate for every GUI recovery route."""
        result = await _plc_bridge_service().request_gui_recovery(command)
        if result.get("ok") is True:
            return result
        return JSONResponse(status_code=409, content=result)

    return (
        _plc_config,
        _plc_bridge_service,
        _plc_status,
        _plc_mutation_payload,
        _plc_lifecycle_failure,
        _gui_emergency_stop,
        _gui_emergency_recovery,
    )
