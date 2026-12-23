"""
File purpose:
- MCP tool wrapper for printer-related operations.

Key classes/functions:
- register_printer_tools

Inputs/outputs:
- Input: ToolRegistry and devices config
- Output: printer.prepare and device.health handlers registered

Dependencies:
- device_bridges.printer_fleet.bridge
- mcp_tools.tool_registry.ToolRegistry

Modification guide:
- Safe places to edit: payload normalization and health response decoration
- Risky places to edit: tool names consumed by specimen and guardian agents
- Related files: agents/specimen/agent.py, device_bridges/printer_fleet/bridge.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from device_bridges.printer_fleet.dispatch import admission, blocked, dispatch

from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager
from mcp_tools.tool_registry import ToolRegistry
from utils.specimen_placement import placement_from_payload
from utils.runtime_paths import RuntimePaths


def register_printer_tools(
    registry: ToolRegistry,
    devices_config: dict[str, Any] | None = None,
    *,
    repo_root: Path | None = None,
    paths: RuntimePaths | None = None,
) -> None:
    """Register printer tools using the selected printer device bridge."""
    def manager():
        return PrinterDeviceBridgeManager.from_devices_config(devices_config or {}, repo_root=repo_root, paths=paths)

    def queue_key(payload):
        payload.pop("_selection", None)
        payload.pop("_admission_error", None)
        try:
            return admission(manager(), payload)
        except (KeyError, ValueError, TypeError) as exc:
            payload["_admission_error"] = blocked(str(exc))
            return "printer:blocked"

    def printer_prepare(payload: dict[str, Any]) -> dict[str, Any]:
        from utils.printing_requirements import bind_requirements
        try:
            return dispatch(manager(), bind_requirements(dict(payload)))
        except OSError as exc:
            # Only the virtual specimen path may convert local I/O errors into
            # degraded simulation evidence; never downgrade physical failures.
            if (payload.get("runtime_mode") == "test" and "_selection" not in payload
                    and not payload.get("allow_test_printer_live")):
                raise
            return blocked(type(exc).__name__)
        except (ValueError, TypeError, KeyError) as exc:
            return blocked(str(exc))

    def device_health(payload: dict[str, Any]) -> dict[str, Any]:
        printer = manager().health(dict(payload or {}))
        return {"ok": bool(printer.get("ok", True)), "printer": printer, "observed_devices": ["printer"],
                "simulator": "mixed" if printer.get("physical_transport") else "active"}

    registry.register("printer.prepare", printer_prepare, device=queue_key)
    registry.register("device.health", device_health)
