"""Device state: AX4LAB web interface."""

from __future__ import annotations

from datetime import datetime, timezone


def bind_device_state(services):
    def _device_state_payload() -> dict[str, object]:
        """Build package-compatible device state from controller health and resources."""
        snapshot = services.controller.display_snapshot()
        state = snapshot.get("state", {}) if isinstance(snapshot.get("state"), dict) else {}
        health = state.get("device_health", {}) if isinstance(state.get("device_health"), dict) else {}
        resources = services._system_resource_snapshot()
        devices: list[dict[str, object]] = []
        for device_id, bridge_state in sorted(health.items()):
            status = str(bridge_state or "unknown")
            devices.append({
                "device_id": str(device_id),
                "name": str(device_id).replace("_", " ").title(),
                "bridge_state": status,
                "last_command": "runtime snapshot",
                "last_heartbeat": datetime.now(timezone.utc).isoformat(),
                "safe_state": "unsafe/review" if status.lower() in {"error", "failed", "unsafe"} else "safe/ready",
                "status": status,
            })
        devices.append({
            "device_id": "gpu",
            "name": "GPU / vLLM",
            "bridge_state": resources.get("gpu", {}).get("status", "unknown") if isinstance(resources.get("gpu"), dict) else "unknown",
            "last_command": "resource telemetry",
            "last_heartbeat": resources.get("updated_at", ""),
            "safe_state": "resource monitor",
            "status": resources.get("gpu", {}).get("status", "unknown") if isinstance(resources.get("gpu"), dict) else "unknown",
            "payload": resources.get("gpu", {}),
        })
        try:
            runtime_contract = services._runtime_ide_contract_payload(snapshot)
            bridge_contracts = runtime_contract.get("device_bridges", []) if isinstance(runtime_contract, dict) else []
        except Exception:
            bridge_contracts = []
        return {
            "ok": True,
            "run_id": services._current_run_id(),
            "devices": devices,
            "bridge_contracts": bridge_contracts,
            "system_resources": resources,
        }

    return _device_state_payload
