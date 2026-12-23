"""Printer fleet: AX4LAB web interface."""

from __future__ import annotations

import asyncio
from fastapi import FastAPI, HTTPException, Request
from device_bridges.bambu_bridge import BambuConnectionMemory, build_bambu_project_file_command_draft
from device_bridges.printer_fleet.instances import LAN
from utils.bambu_material_priority import load_priority, bind_artifact, material_artifact_path
from app.printer_requests import (
    PrinterConnectionRequest,
    FleetInstanceRequest,
    PrinterFleetSelectionRequest,
    PrinterUploadPathProbeRequest,
    PrinterStartCommandDraftRequest,
)
from app.routes.printer_profiles import _redacted_selected_printer_connection, _reserve_manual_printer


def install_printer_fleet(app: FastAPI, services):
    @app.get("/api/printer/fleet")
    async def get_printer_fleet() -> dict[str, object]:
        """List all registrations, including observers and inactive printers."""
        return services._fleet_editor().fleet_payload()

    @app.post("/api/printer/fleet")
    async def post_printer_fleet(req: PrinterFleetSelectionRequest) -> dict[str, object]:
        """Persist the active printer profile without enabling automatic fallback."""
        manager = services._fleet_editor()
        try:
            from device_bridges.printer_fleet.management import save_policy
            return save_policy(manager, req.profile_id, req.policy, req.allowed_profile_ids)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _edit_instance(req, *, verify=False, connection=False):
        from device_bridges.printer_fleet.management import Conflict, change
        try:
            key = change(services._fleet_editor(), req, verify=verify, connection=connection)
            return {"ok": True, "profile_id": key}
        except Conflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/printer/fleet/{profile_id}/observe")
    async def get_printer_observation(profile_id: str):
        from device_bridges.printer_fleet.management import observe
        try:
            return await asyncio.to_thread(observe, services._fleet_editor(), profile_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Select a read-only printer") from exc

    @app.post("/api/printer/fleet/instances")
    async def post_fleet_instance(req: FleetInstanceRequest):
        fields = req.model_dump(exclude_unset=True)
        if req.profile_id and req.revision is None:
            raise HTTPException(status_code=409, detail="Expected printer revision")
        fields["protocol"] = req.protocol
        return _edit_instance(fields)

    @app.post("/api/printer/fleet/verify")
    async def verify_fleet_instance(req: FleetInstanceRequest):
        return await asyncio.to_thread(_edit_instance, req.model_dump(exclude_unset=True), verify=True)

    @app.get("/api/printer/connection")
    async def get_printer_connection() -> dict[str, object]:
        """Return editable selected-printer bridge connection fields without secrets."""
        manager = services._printer_bridge_manager()
        return {"ok": True, "connection": _redacted_selected_printer_connection(manager)}

    @app.post("/api/printer/connection")
    async def post_printer_connection(req: PrinterConnectionRequest, request: Request) -> dict[str, object]:
        """Persist selected-printer bridge connection memory from the 3D GUI."""
        manager = services._printer_bridge_manager()
        selected_profile, _reason = manager.fleet_selection()
        memory = BambuConnectionMemory(selected_profile.connection_memory_path)
        expected = request.headers.get("x-printer-id")
        if expected and selected_profile.profile_id != expected:
            raise HTTPException(status_code=409, detail="Active printer changed")
        _edit_instance({**req.model_dump(), "profile_id": selected_profile.profile_id,
                        "revision": selected_profile.revision}, connection=True)
        return {
            "ok": True,
            "connection": memory.redacted(),
            "message": "Bambu Lab bridge connection saved.",
        }

    @app.post("/api/printer/upload-path-probe")
    async def post_printer_upload_path_probe(req: PrinterUploadPathProbeRequest) -> dict[str, object]:
        """Probe Bambu FTPS candidate upload paths using a small marker file that is deleted immediately."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "provider": selected_profile.provider,
                "failure_code": "BAMBU_UPLOAD_PATH_PROBE_NOT_APPLICABLE",
                "message": "Upload path probing is only implemented for the Bambu Lab bridge.",
            }
        memory = BambuConnectionMemory(selected_profile.connection_memory_path)
        connection = memory.load()
        auth = connection.get("auth") if isinstance(connection.get("auth"), dict) else {}
        from experiments.resource_claims import ClaimStore
        manual = _reserve_manual_printer(manager, "upload_probe")
        try:
            result = manager.ftps_client.probe_upload_paths(
                host=str(connection.get("host") or ""),
                username=str(auth.get("username") or "bblp"),
                access_code=str(auth.get("access_code") or ""),
                timeout_sec=float(req.timeout_sec),
                candidate_dirs=[str(item) for item in req.candidate_dirs],
            )
        finally:
            # A marker probe never dispatches a print job.
            ClaimStore(manager.memory_root).record(manual["action"], {"not_dispatched": True})
        return {
            **result,
            "tool": "printer.bambu.upload_path_probe",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection": memory.redacted(),
        }

    def _priority_project_file_draft(manager, req, **kwargs):
        root = getattr(manager, "repo_root", services.resolve_path("."))
        try:
            policy = load_priority(path=(manager.profile_root() / "bambu_material_priority.json"))
        except (OSError, ValueError):
            return {"ok": False, "failure_code": "BAMBU_MATERIAL_PRIORITY_INVALID", "will_publish": False, "start_enabled": False}
        selection = {"ok": True, "enabled": False}
        if policy["enabled"] and getattr(req, "mode", "live") == "test":
            return {**build_bambu_project_file_command_draft(**kwargs),
                    "material_selection": {"ok": True, "enabled": False, "status": "deferred_virtual"}}
        if policy["enabled"]:
            selection = manager.resolve_material_selection(req.model_dump())
            path = material_artifact_path(getattr(req, "artifact_path", "") or kwargs.get("remote_path"), root, paths=services.RUNTIME_PATHS)
            selection = bind_artifact(selection, path, kwargs.get("plate_id", 1))
            if not selection["ok"]:
                return {"ok": False, "failure_code": selection["failure_code"], "material_selection": selection,
                        "will_publish": False, "start_enabled": False}
            kwargs["use_ams"] = bool(selection.get("enabled"))
            kwargs["ams_mapping"] = selection.get("ams_mapping")
        return {**build_bambu_project_file_command_draft(**kwargs), "material_selection": selection}

    @app.post("/api/printer/start-command-draft")
    async def post_printer_start_command_draft(req: PrinterStartCommandDraftRequest) -> dict[str, object]:
        """Build a Bambu MQTT project_file command draft without publishing or starting a print."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "provider": selected_profile.provider,
                "failure_code": "BAMBU_START_COMMAND_DRAFT_NOT_APPLICABLE",
                "message": "Start command drafts are only implemented for the Bambu Lab bridge.",
                "will_publish": False,
                "start_enabled": False,
            }
        memory = BambuConnectionMemory(selected_profile.connection_memory_path)
        connection = memory.redacted()
        draft = _priority_project_file_draft(manager, req,
            serial=str(connection.get("serial") or ""),
            remote_path=req.remote_path,
            subtask_name=req.subtask_name,
            plate_id=req.plate_id,
            use_ams=req.use_ams,
            ams_mapping=req.ams_mapping,
            timelapse=req.timelapse,
            bed_leveling=req.bed_leveling,
            flow_cali=req.flow_cali,
            vibration_cali=req.vibration_cali,
            layer_inspect=req.layer_inspect,
        )
        return {
            **draft,
            "tool": "printer.bambu.start_command_draft",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection": connection,
        }

    return _priority_project_file_draft
