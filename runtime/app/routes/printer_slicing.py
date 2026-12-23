"""Printer slicing: AX4LAB web interface."""

from __future__ import annotations

import hashlib
import shutil
import uuid
from pathlib import Path
from urllib.parse import quote
from fastapi import FastAPI, HTTPException, Request
from device_bridges.bambu_bridge import BambuConnectionMemory, validate_bambu_project_file_local_artifact
from device_bridges.printer_fleet.instances import LAN
from utils.specimen_placement import validate_sliced_placement
from app.printer_requests import (
    PrinterBambuAutoejectionPatchRequest,
    PrinterStartGateRequest,
    PrinterSpcReadinessRequest,
    PrinterBambuSliceArtifactRequest,
    PrinterHttpArtifactRouteRequest,
    PrinterBambuPrestartCheckRequest,
)
from app.routes.printer_profiles import _safe_bambu_http_filename
from app.routes.printer_video import _sanitize_bambu_video_payload


def _bambu_prestart_step(step_id: str, label: str, result: dict[str, object], *, ok: bool | None = None) -> dict[str, object]:
    """Compact one backend result into an operator-facing pre-start step."""
    resolved_ok = bool(result.get("ok")) if ok is None else bool(ok)
    detail = (
        result.get("failure_code")
        or result.get("status")
        or result.get("message")
        or result.get("artifact_url")
        or result.get("sliced_artifact_path")
        or ""
    )
    return {
        "id": step_id,
        "label": label,
        "status": "ok" if resolved_ok else "blocked",
        "ok": resolved_ok,
        "detail": str(detail),
    }


def install_printer_slicing(app: FastAPI, services):
    @app.post("/api/printer/bambu-slice-artifact")
    async def post_printer_bambu_slice_artifact(req: PrinterBambuSliceArtifactRequest) -> dict[str, object]:
        """Create a real Bambu sliced artifact from STL/3MF without upload or print start."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.bambu.slice_artifact",
                "provider": selected_profile.provider,
                "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
                "failure_code": "BAMBU_SLICE_ARTIFACT_NOT_APPLICABLE",
                "message": "Bambu Studio slicing is only implemented for the Bambu Lab bridge.",
                "will_publish": False,
                "start_enabled": False,
            }
        runner = manager.slicer_runner()
        placement = req.specimen_placement.model_dump() if req.specimen_placement is not None else services.load_print_profile(path=manager.profile_root() / "printer_profile.json").get("specimen_placement")
        result = runner.slice(
            source_path=req.source_path,
            specimen_placement=placement,
            specimen_id=req.specimen_id,
            load_settings=req.load_settings or None,
            load_filaments=req.load_filaments or None,
            extra_args=req.extra_args,
            timeout_sec=req.timeout_sec,
        )
        artifact = {
            "source_path": result.get("source_path", req.source_path),
            "sliced_artifact_path": result.get("sliced_artifact_path", ""),
            "size_bytes": result.get("size_bytes", 0),
            "sha256": result.get("sha256", ""),
        }
        return {
            **result,
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "slicer": result.get("slicer") or services._selected_printer_slicer_payload(manager),
            "artifact": artifact,
            "will_publish": False,
            "start_enabled": False,
        }

    @app.post("/api/printer/bambu-autoejection-patch")
    async def post_printer_bambu_autoejection_patch(req: PrinterBambuAutoejectionPatchRequest) -> dict[str, object]:
        """Patch a Bambu sliced artifact with native G-code autoejection without publishing."""
        manager = services._printer_bridge_manager()
        result = manager.patch_bambu_autoejection_artifact(
            source_path=req.artifact_path,
            specimen_id=req.specimen_id,
            position=req.position,
            plate_id=req.plate_id,
            loop_index=req.loop_index,
            run_id=req.run_id,
            validate_only=req.validate_only,
        )
        return result

    @app.post("/api/printer/http-artifact-route")
    async def post_printer_http_artifact_route(req: PrinterHttpArtifactRouteRequest, request: Request) -> dict[str, object]:
        """Expose a sliced Bambu artifact through an HTTP URL the printer can fetch."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "provider": selected_profile.provider,
                "failure_code": "BAMBU_HTTP_ARTIFACT_ROUTE_NOT_APPLICABLE",
                "message": "HTTP artifact routing is only implemented for the Bambu Lab bridge.",
            }
        memory = BambuConnectionMemory(selected_profile.connection_memory_path)
        connection = memory.redacted()
        source = services._safe_bambu_http_artifact_source(req.artifact_path)
        artifact_plate_validation = validate_bambu_project_file_local_artifact(source, plate_id=req.plate_id)
        if not artifact_plate_validation.get("ok"):
            raise HTTPException(
                status_code=400,
                detail=str(artifact_plate_validation.get("failure_code") or "BAMBU_PROJECT_FILE_PARAM_MISMATCH"),
            )
        token = uuid.uuid4().hex
        filename = _safe_bambu_http_filename(source)
        export_path = services._safe_bambu_http_export_path(token, filename)
        export_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, export_path)
        source_manifest = Path(f"{source}.manifest.json")
        export_manifest = Path(f"{export_path}.manifest.json")
        if source_manifest.exists() and source_manifest.is_file():
            shutil.copy2(source_manifest, export_manifest)
        digest = hashlib.sha256(export_path.read_bytes()).hexdigest()
        public_base = services._bambu_http_public_base_url(
            request,
            printer_host=str(connection.get("host") or ""),
            override=req.public_base_url,
        )
        url_path = f"/printer-artifacts/bambu/{token}/{quote(filename, safe='')}"
        artifact_url = f"{public_base}{url_path}"
        manager.bind_finish_export(export_path, artifact_url, req.plate_id, digest,
                                   automatic=bool(req.verify_fetch and not req.public_base_url))
        draft = services._priority_project_file_draft(manager, req,
            serial=str(connection.get("serial") or ""),
            remote_path=artifact_url,
            subtask_name=req.subtask_name or source.stem,
            plate_id=req.plate_id,
            use_ams=req.use_ams,
            ams_mapping=req.ams_mapping,
            timelapse=req.timelapse,
            bed_leveling=req.bed_leveling,
            flow_cali=req.flow_cali,
            vibration_cali=req.vibration_cali,
            layer_inspect=req.layer_inspect,
        )
        if not draft.get("ok"):
            raise HTTPException(status_code=400, detail=str(draft.get("failure_code") or "BAMBU_HTTP_ARTIFACT_DRAFT_FAILED"))
        from device_bridges.printer_fleet.artifact_delivery import refresh
        import asyncio
        delivery_error = await asyncio.to_thread(refresh, manager, artifact_url, req.plate_id) if req.verify_fetch else ""
        fetch_probe = (
            {"ok": False, "failure_code": delivery_error, "message": "Printer file route unavailable."}
            if delivery_error else
            await services._probe_bambu_http_artifact_fetch(
                artifact_url,
                expected_sha256=digest,
                timeout_sec=req.fetch_timeout_sec,
            )
            if req.verify_fetch
            else {
                "ok": False,
                "skipped": True,
                "failure_code": "BAMBU_HTTP_ARTIFACT_FETCH_PROBE_SKIPPED",
                "message": "Artifact URL fetch probe was skipped by request.",
            }
        )
        printer_fetch_ready = bool(fetch_probe.get("ok"))
        operator_actions = [
            {
                "code": "BAMBU_HTTP_ARTIFACT_FETCH_VERIFIED",
                "severity": "info",
                "message": "AX4LAB served the prepared artifact URL and sha256 matched. MQTT publish is still disabled until explicit approval.",
            }
        ] if printer_fetch_ready else [
            {
                "code": str(fetch_probe.get("failure_code") or "BAMBU_HTTP_ARTIFACT_SERVER_BIND_CHECK_REQUIRED"),
                "severity": "warning",
                "message": (
                    f"{fetch_probe.get('message') or 'Artifact URL fetch probe failed.'} "
                    "Ensure the AX4LAB server is bound to a LAN-reachable host/port before publishing this draft to the printer."
                ),
            }
        ]
        return {
            "ok": True,
            "tool": "printer.bambu.http_artifact_route",
            "provider": selected_profile.provider,
            "selected_printer": manager._selected_printer_payload(selected_profile, selection_reason),
            "connection": connection,
            "artifact": {
                "source_path": str(source),
                "export_path": str(export_path),
                "filename": filename,
                "size_bytes": export_path.stat().st_size,
                "sha256": digest,
                "manifest_path": str(export_manifest) if export_manifest.exists() else "",
            },
            "artifact_plate_validation": artifact_plate_validation,
            "artifact_url": artifact_url,
            "artifact_url_path": url_path,
            "server_fetch_probe": fetch_probe,
            "printer_fetch_ready": printer_fetch_ready,
            "start_command_draft": draft,
            "will_publish": False,
            "start_enabled": False,
            "operator_actions": operator_actions,
        }

    @app.post("/api/printer/bambu-prestart-check")
    async def post_printer_bambu_prestart_check(req: PrinterBambuPrestartCheckRequest, request: Request) -> dict[str, object]:
        """Run the Bambu pre-start path up to guarded start readiness without publishing."""
        manager = services._printer_bridge_manager()
        selected_profile, selection_reason = manager.fleet_selection()
        selected_printer = manager._selected_printer_payload(selected_profile, selection_reason)
        if selected_profile.protocol != LAN:
            return {
                "ok": False,
                "tool": "printer.bambu.prestart_check",
                "provider": selected_profile.provider,
                "selected_printer": selected_printer,
                "status": "blocked",
                "failure_code": "BAMBU_PRESTART_CHECK_NOT_APPLICABLE",
                "message": "Bambu pre-start check is only implemented for the Bambu Lab bridge.",
                "will_publish": False,
                "published": False,
                "start_enabled": False,
            }

        steps: list[dict[str, object]] = []
        try:
            camera_probe = manager.video_status({})
        except Exception as exc:
            camera_probe = {
                "ok": False,
                "tool": "printer.bambu.video_status",
                "status": "blocked",
                "failure_code": "BAMBU_PRESTART_CAMERA_STATUS_FAILED",
                "message": str(exc),
                "video_status": {
                    "ok": False,
                    "status": "blocked",
                    "failure_code": "BAMBU_PRESTART_CAMERA_STATUS_FAILED",
                    "blockers": ["BAMBU_PRESTART_CAMERA_STATUS_FAILED"],
                },
                "device_screen": {},
            }
        camera_probe = _sanitize_bambu_video_payload(camera_probe)
        video_status = camera_probe.get("video_status") if isinstance(camera_probe.get("video_status"), dict) else {}
        camera_device_screen = camera_probe.get("device_screen") if isinstance(camera_probe.get("device_screen"), dict) else {}
        steps.append(_bambu_prestart_step("camera_status", "Bambu camera/video status", camera_probe))
        source_path = str(req.source_path or "").strip()
        artifact_path = str(req.artifact_path or "").strip()
        slice_result: dict[str, object] = {}
        if source_path:
            slice_result = await post_printer_bambu_slice_artifact(
                PrinterBambuSliceArtifactRequest(
                    source_path=source_path,
                    specimen_placement=req.specimen_placement,
                    specimen_id=req.specimen_id,
                    load_settings=req.load_settings,
                    load_filaments=req.load_filaments,
                    extra_args=req.extra_args,
                    timeout_sec=req.timeout_sec,
                )
            )
            steps.append(_bambu_prestart_step("slice_artifact", "Bambu Studio slicing", slice_result))
            artifact_path = str(slice_result.get("sliced_artifact_path") or "")
            if not slice_result.get("ok"):
                return {
                    "ok": False,
                    "tool": "printer.bambu.prestart_check",
                    "provider": selected_profile.provider,
                    "selected_printer": selected_printer,
                    "status": "blocked",
                    "failure_code": str(slice_result.get("failure_code") or "BAMBU_PRESTART_SLICE_FAILED"),
                    "steps": steps,
                    "video_status": video_status,
                    "device_screen": camera_device_screen,
                    "slice_artifact": slice_result,
                    "sliced_artifact_path": artifact_path,
                    "will_publish": False,
                    "published": False,
                    "start_enabled": False,
                    "message": "Bambu pre-start check stopped before transfer because slicing failed.",
                }
        else:
            steps.append(
                {
                    "id": "slice_artifact",
                    "label": "Bambu Studio slicing",
                    "status": "skipped" if artifact_path else "blocked",
                    "ok": bool(artifact_path),
                    "detail": "using existing sliced artifact" if artifact_path else "source_path or artifact_path required",
                }
            )
            if not artifact_path:
                return {
                    "ok": False,
                    "tool": "printer.bambu.prestart_check",
                    "provider": selected_profile.provider,
                    "selected_printer": selected_printer,
                    "status": "blocked",
                    "failure_code": "BAMBU_PRESTART_ARTIFACT_REQUIRED",
                    "steps": steps,
                    "video_status": video_status,
                    "device_screen": camera_device_screen,
                    "will_publish": False,
                    "published": False,
                    "start_enabled": False,
                    "message": "Provide a source STL/3MF or an existing sliced artifact path.",
                }

        placement = req.specimen_placement.model_dump() if req.specimen_placement is not None else services.load_print_profile(path=manager.profile_root() / "printer_profile.json").get("specimen_placement")
        # Retain the effective machine area proven by this slice, rather than
        # reinterpreting a custom profile against the default X2D region.
        sliced_placement_check = slice_result.get("placement_validation") or {}
        slice_area = {key: sliced_placement_check[key] for key in ("bed_bounds_xy_mm", "allowed_bounds_xy_mm")
                      if key in sliced_placement_check}
        placement_check = validate_sliced_placement(Path(artifact_path), placement, area=slice_area or None)
        steps.append(_bambu_prestart_step("specimen_placement", "Specimen center validation", placement_check))
        if not placement_check["ok"]:
            return {"ok": False, "status": "blocked", "failure_code": placement_check["failure_code"],
                    "steps": steps, "placement_validation": placement_check, "will_publish": False,
                    "published": False, "start_enabled": False}

        autoejection_patch: dict[str, object] = {}
        autoejection_status = manager.autoejection_status()
        if autoejection_status.get("retained_on_bed") or (
            autoejection_status.get("can_run_test") and autoejection_status.get("native_gcode_patch")
        ):
            autoejection_patch = manager.patch_bambu_autoejection_artifact(
                source_path=artifact_path,
                specimen_id=req.specimen_id,
                plate_id=req.plate_id,
                run_id=req.run_id or services._current_run_id(),
            )
            steps.append(_bambu_prestart_step("autoejection_patch", "Bambu G-code autoejection patch", autoejection_patch))
            artifact_path = str(autoejection_patch.get("patched_artifact_path") or "")
            if not autoejection_patch.get("ok") or not artifact_path:
                return {
                    "ok": False,
                    "tool": "printer.bambu.prestart_check",
                    "provider": selected_profile.provider,
                    "selected_printer": selected_printer,
                    "status": "blocked",
                    "failure_code": str(autoejection_patch.get("failure_code") or "BAMBU_PRESTART_AUTOEJECTION_PATCH_FAILED"),
                    "steps": steps,
                    "video_status": video_status,
                    "device_screen": camera_device_screen,
                    "slice_artifact": slice_result,
                    "autoejection_patch": autoejection_patch,
                    "sliced_artifact_path": artifact_path,
                    "will_publish": False,
                    "published": False,
                    "start_enabled": False,
                    "message": "Bambu pre-start check stopped before transfer because native autoejection patching failed.",
                }

        try:
            http_route = await post_printer_http_artifact_route(
                PrinterHttpArtifactRouteRequest(
                    material=req.material,
                    artifact_path=artifact_path,
                    public_base_url=req.public_base_url,
                    subtask_name=req.subtask_name or req.specimen_id or "atr-bambu-prestart",
                    plate_id=req.plate_id,
                    use_ams=req.use_ams,
                    ams_mapping=req.ams_mapping,
                    timelapse=req.timelapse,
                    bed_leveling=req.bed_leveling,
                    flow_cali=req.flow_cali,
                    vibration_cali=req.vibration_cali,
                    layer_inspect=req.layer_inspect,
                    verify_fetch=req.verify_fetch,
                    fetch_timeout_sec=req.fetch_timeout_sec,
                ),
                request,
            )
        except HTTPException as exc:
            http_route = {
                "ok": False,
                "tool": "printer.bambu.http_artifact_route",
                "failure_code": str(exc.detail),
                "message": str(exc.detail),
                "printer_fetch_ready": False,
            }
        http_ok = bool(http_route.get("ok")) and bool(http_route.get("printer_fetch_ready"))
        steps.append(_bambu_prestart_step("http_artifact_route", "HTTP artifact route", http_route, ok=http_ok))
        if not http_ok:
            return {
                "ok": False,
                "tool": "printer.bambu.prestart_check",
                "provider": selected_profile.provider,
                "selected_printer": selected_printer,
                "status": "blocked",
                "failure_code": str(
                    http_route.get("failure_code")
                    or (http_route.get("server_fetch_probe", {}) if isinstance(http_route.get("server_fetch_probe"), dict) else {}).get("failure_code")
                    or "BAMBU_PRESTART_HTTP_ARTIFACT_NOT_VERIFIED"
                ),
                "steps": steps,
                "video_status": video_status,
                "device_screen": camera_device_screen,
                "slice_artifact": slice_result,
                "autoejection_patch": autoejection_patch,
                "http_artifact_route": http_route,
                "sliced_artifact_path": artifact_path,
                "artifact_url": str(http_route.get("artifact_url") or ""),
                "will_publish": False,
                "published": False,
                "start_enabled": False,
                "message": "Bambu pre-start check stopped before start gate because the printer-reachable artifact route is not verified.",
            }

        artifact_url = str(http_route.get("artifact_url") or "")
        start_req = PrinterStartGateRequest(
            material=req.material,
            remote_path=artifact_url,
            subtask_name=req.subtask_name or req.specimen_id or "atr-bambu-prestart",
            plate_id=req.plate_id,
            use_ams=req.use_ams,
            ams_mapping=req.ams_mapping,
            timelapse=req.timelapse,
            bed_leveling=req.bed_leveling,
            flow_cali=req.flow_cali,
            vibration_cali=req.vibration_cali,
            layer_inspect=req.layer_inspect,
            operator_confirmed=req.operator_confirmed,
            guardian_approved=req.guardian_approved,
            dry_run=req.dry_run,
            door_or_front_path_clear=req.door_or_front_path_clear,
            ejection_ramp_or_bin_ready=req.ejection_ramp_or_bin_ready,
            toolhead_cover_secured=req.toolhead_cover_secured,
            release_surface_confirmed=req.release_surface_confirmed,
            release_surface_profile=req.release_surface_profile,
            first_ejection_supervised=req.first_ejection_supervised,
        )
        start_gate = await services.post_printer_start_gate(start_req)
        steps.append(_bambu_prestart_step("start_gate", "Guarded start gate", start_gate, ok=bool(start_gate.get("ready_to_publish"))))
        spc_readiness = await services.post_printer_spc_readiness(
            PrinterSpcReadinessRequest(
                mode=req.mode,
                **start_req.model_dump(),
            )
        )
        steps.append(
            _bambu_prestart_step(
                "spc_readiness",
                "SPC readiness report",
                spc_readiness,
                ok=bool(spc_readiness.get("ready_for_live_print")),
            )
        )
        autoejection_handoff = (
            spc_readiness.get("autoejection_handoff") if isinstance(spc_readiness.get("autoejection_handoff"), dict) else {}
        )
        if autoejection_handoff:
            steps.append(
                {
                    "id": "autoejection_handoff",
                    "label": "Autoejection handoff",
                    "status": "ok",
                    "ok": True,
                    "detail": str(autoejection_handoff.get("routine_id") or "configured"),
                }
            )
        ready_to_publish = bool(start_gate.get("ready_to_publish"))
        return {
            "ok": bool(http_ok and ready_to_publish),
            "tool": "printer.bambu.prestart_check",
            "provider": selected_profile.provider,
            "selected_printer": selected_printer,
            "status": "ready_to_publish_not_started" if ready_to_publish else "blocked",
            "steps": steps,
            "video_status": video_status,
            "device_screen": camera_device_screen,
            "slice_artifact": slice_result,
            "autoejection_patch": autoejection_patch,
            "http_artifact_route": http_route,
            "start_gate": start_gate,
            "spc_readiness": spc_readiness,
            "autoejection_handoff": autoejection_handoff,
            "sliced_artifact_path": artifact_path,
            "artifact_url": artifact_url,
            "ready_to_publish": ready_to_publish,
            "will_publish": False,
            "published": False,
            "start_enabled": ready_to_publish,
            "message": (
                "Bambu artifact, HTTP route, and guarded start gate are ready. No MQTT command was published."
                if ready_to_publish
                else "Bambu pre-start check completed with blockers. No MQTT command was published."
            ),
        }
