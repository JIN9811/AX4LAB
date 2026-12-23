"""Runtime state: AX4LAB web interface."""

from __future__ import annotations

from typing import Literal
from fastapi import FastAPI
from utils.equipment_runtime_service import EquipmentRuntimeService
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID


def install_runtime_state(app: FastAPI, services):
    from app import virtual_lab_progress
    virtual_lab_progress.install(app, services)

    @app.get("/api/state")
    async def get_state(view: Literal["full", "display"] = "full") -> dict[str, object]:
        """Return current controller state plus host/GPU resource telemetry."""
        snapshot = services.controller.display_snapshot() if view == "display" else services.controller.snapshot()
        controller_state = snapshot.get("state") if isinstance(snapshot.get("state"), dict) else {}
        equipment_execution = services._equipment_runtime_service().latest(
            run_id=str(controller_state.get("run_id") or "")
        )
        snapshot["equipment_runtime"] = {
            "execution": equipment_execution,
            "projection": EquipmentRuntimeService.project(equipment_execution) if equipment_execution else None,
        }
        snapshot["system_resources"] = services._system_resource_snapshot()
        snapshot["guardian_status"] = services._guardian_status_payload(snapshot=snapshot)
        snapshot["runtime_ide_contract"] = services._runtime_ide_contract_payload(snapshot)
        return snapshot

    @app.get("/api/guardian/status")
    async def get_guardian_status(run_id: str | None = None) -> dict[str, object]:
        """Return a Guardian graph-wide safety monitor/report payload."""
        return services._guardian_status_payload(run_id=run_id)

    @app.get("/api/runs/{run_id}/guardian/status")
    async def get_run_guardian_status(run_id: str) -> dict[str, object]:
        """Return Guardian monitor/report payload for the requested run."""
        return services._guardian_status_payload(run_id=run_id)

    @app.get("/api/runtime/state")
    async def get_runtime_state_compat() -> dict[str, object]:
        """Compatibility alias for the package-specified runtime state endpoint."""
        snapshot = await get_state()
        return {"ok": True, "compatibility": "atr_live_gui_package", **snapshot}

    @app.get("/api/runtime/agent-manifests")
    async def get_runtime_agent_manifests() -> dict[str, object]:
        """Return graph/module/UI-derived agent manifests for Live GUI consumers."""
        return services._runtime_agent_manifests_payload()

    @app.get("/api/devices/state")
    async def get_devices_state_compat() -> dict[str, object]:
        """Compatibility endpoint exposing device/resource state for Live GUI consumers."""
        return services._device_state_payload()

    @app.get("/api/bridges")
    async def get_runtime_bridge_registry() -> dict[str, object]:
        """Return graph-backed device bridge manifests."""
        return services._runtime_bridge_registry_payload(PRIMARY_RUNTIME_GRAPH_ID)
