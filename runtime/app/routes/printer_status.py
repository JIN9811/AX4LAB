"""Printer status: AX4LAB web interface."""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qsl, urlencode, urlparse
from typing import Literal
from fastapi import FastAPI, HTTPException
from orchestrator.state import Stage
from app.routes.printer_profiles import _redacted_selected_printer_connection
from app.routes.printer_video import _sanitize_bambu_video_payload


def _monitor_payload(payload, profile_id, assigned):
    if profile_id is None:
        return payload
    selected = payload.get("selected_printer") or {}
    if selected.get("profile_id") not in (None, "", profile_id):
        raise HTTPException(status_code=409, detail="Printer status belongs to a different printer.")
    params = {"assigned": "1"} if assigned else {}
    params["profile_id"] = profile_id

    def pin(panel):
        panel = dict(panel)
        for key in ("proxy_url", "snapshot_url"):
            url = panel.get(key)
            if isinstance(url, str) and url.startswith("/api/printer/video-"):
                parts = urlparse(url)
                query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                         if k not in ("assigned", "profile_id")]
                panel[key] = parts._replace(query=urlencode(query + list(params.items()))).geturl()
        return panel

    result = pin(payload)
    result["selected_printer"] = {**selected, "profile_id": profile_id}
    if isinstance(payload.get("video_status"), dict):
        result["video_status"] = pin(payload["video_status"])
    if isinstance(payload.get("device_screen"), dict):
        screen = result["device_screen"] = dict(payload["device_screen"])
        for key in ("camera", "camera_panel"):
            if isinstance(screen.get(key), dict):
                screen[key] = pin(screen[key])
    return result


def install_printer_status(app: FastAPI, services):
    def _printer_monitor(assigned=False):
        manager = services._printer_bridge_manager()
        if assigned:
            binding = (services.controller._state.run_metadata.get("specimen_result") or {}).get("device_assignment")
            if binding:
                from device_bridges.printer_fleet.dispatch import bound_manager
                return bound_manager(manager, binding)
        return manager

    def _pinned_monitor(assigned, profile_id):
        """A tab can assert the active/run identity, never select a device."""
        try:
            manager = services._printer_monitor(assigned)
            workspace = services._printer_request.get()
            if assigned or profile_id is not None or workspace is not None:
                profile, _ = manager.fleet_selection()
                if (not profile.enabled or profile.read_only
                        or (profile_id is not None and profile.profile_id != profile_id)
                        or (workspace is not None and workspace.fleet_selection()[0].profile_id != profile.profile_id)):
                    raise ValueError("Printer changed. Refresh the printer list.")
                profile_id = profile.profile_id
            return manager, profile_id
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="Printer binding changed. Refresh the printer list.") from exc

    @app.get("/api/printer/status")
    async def get_printer_status(mode: Literal["live", "test"] = "live", emit: bool = False,
                                 profile_id: str | None = None) -> dict[str, object]:
        """Return selected-printer fleet/device status for GUI display."""
        manager, pinned = await asyncio.to_thread(_pinned_monitor, emit, profile_id)
        health = await asyncio.to_thread(
            manager.prepare,
            {
                "runtime_mode": mode,
                "health_only": True,
                "status_only": True,
                "skip_ftps_probe": True,
            },
        )
        health = _monitor_payload(health, pinned, emit)
        connection = _redacted_selected_printer_connection(manager)
        profile = services._selected_print_profile(manager)
        config = manager.config
        result = {
            "ok": bool(health.get("ok")),
            "tool": "printer.status",
            "status": health.get("state") or health.get("status") or ("ready" if health.get("ok") else "blocked"),
            "failure_code": health.get("failure_code", ""),
            "mode": mode,
            "provider": health.get("provider", config.default_profile.provider),
            "selected_printer": health.get("selected_printer", {}),
            "available_printers": health.get("available_printers", manager.available_printers()),
            "automatic_fallback": bool(health.get("automatic_fallback", config.allow_automatic_fallback)),
            "connection": connection,
            "live_gates": {
                "allow_status": True,
                "allow_upload": bool(health.get("device_screen", {}).get("actions", {}).get("can_upload", False)),
                "allow_start_print": bool(health.get("device_screen", {}).get("actions", {}).get("can_start_print", False)),
                "allow_ejection": bool(health.get("autoejection", {}).get("enabled", False)),
            },
            "auto_ejection": {
                "enabled": bool(health.get("autoejection", {}).get("enabled", False)),
                "method": health.get("autoejection", {}).get("provider", "none"),
                "mode": health.get("autoejection", {}).get("status", "not_configured"),
            },
            "slicer": services._selected_printer_slicer_payload(manager),
            "profile": profile,
            "profile_path": str(manager.profile_root() / "printer_profile.json"),
            "device_screen": health.get("device_screen", {}),
            "preprint_gate": health.get("preprint_gate", {}),
            "operator_actions": health.get("operator_actions", []),
            "health": health,
        }
        if emit:
            await services.controller.emit_workspace_result(
                workspace="printer",
                tool="printer.status",
                result=result,
                stage=Stage.SPECIMEN,
                module_id="specimen",
                agent="specimen_agent",
                workflow="printer_status_monitor",
                event_type="workspace_monitor_snapshot",
                mirror_live_message=False,
            )
        return result

    @app.get("/api/printer/video-status")
    async def get_printer_video_status(assigned: bool = False, profile_id: str | None = None) -> dict[str, object]:
        """Probe selected Bambu live-view readiness without exposing access-code secrets."""
        manager, pinned = await asyncio.to_thread(_pinned_monitor, assigned, profile_id)
        payload = _sanitize_bambu_video_payload(await asyncio.to_thread(manager.video_status, {}))
        return _monitor_payload(payload, pinned, assigned)

    return (
        _printer_monitor,
        _pinned_monitor,
    )
