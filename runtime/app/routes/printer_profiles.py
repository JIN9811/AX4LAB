"""Printer profiles: AX4LAB web interface."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from pathlib import Path
from urllib.parse import unquote, urlparse
import httpx
from fastapi import HTTPException, Request
from device_bridges.bambu_bridge import BambuConnectionMemory, PrinterDeviceBridgeManager
from utils.printer_profile import adapt_print_profile_for_provider


def _reserve_manual_printer(manager, operation):
    from device_bridges.printer_fleet.dispatch import manual_intent, ready_before_effect
    from experiments.resource_claims import ClaimStore
    try:
        binding = manual_intent(manager, operation)
        try:
            if not ready_before_effect(manager, binding):
                raise ValueError("Printer no longer ready on the selected route")
        except Exception:
            ClaimStore(manager.memory_root).record(binding["action"], {"not_dispatched": True})
            raise
        manager._dispatch_binding = binding
        return binding
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _record_manual_printer(manager, binding, task):
    from experiments.resource_claims import ClaimStore
    ClaimStore(manager.memory_root).record(binding["action"], {"task_id": task})


def _redacted_selected_printer_connection(manager: PrinterDeviceBridgeManager) -> dict[str, object]:
    profile, _reason = manager.fleet_selection()
    return BambuConnectionMemory(profile.connection_memory_path).redacted()


def _host_is_loopback_or_unspecified(host: str) -> bool:
    normalized = str(host or "").strip().lower()
    if not normalized or normalized == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_unspecified)


def _detect_printer_reachable_host(printer_host: str) -> str:
    """Return the local interface IP that would route to the printer host."""
    if not printer_host:
        return ""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(1.0)
        sock.connect((printer_host, 9))
        return str(sock.getsockname()[0])
    except OSError:
        return ""
    finally:
        sock.close()


def _safe_bambu_http_filename(source: Path) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", source.name).strip("._")
    return name or "bambu_artifact.gcode.3mf"


def _load_bambu_autoejection_manifest_for_artifact(artifact_path: Path | None) -> dict[str, object]:
    if artifact_path is None:
        return {}
    manifest_path = Path(f"{artifact_path}.manifest.json")
    if not manifest_path.exists() or not manifest_path.is_file():
        return {}
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    return {**payload, "manifest_path": str(manifest_path)}


async def _probe_bambu_http_artifact_fetch(
    artifact_url: str,
    *,
    expected_sha256: str,
    timeout_sec: float = 3.0,
) -> dict[str, object]:
    """Fetch the prepared artifact URL and compare bytes before treating it as a transfer route."""
    parsed = urlparse(str(artifact_url or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {
            "ok": False,
            "failure_code": "BAMBU_HTTP_ARTIFACT_PROBE_URL_INVALID",
            "message": "Artifact URL is not an HTTP(S) URL.",
        }
    try:
        async with httpx.AsyncClient(timeout=float(timeout_sec), follow_redirects=True) as client:
            response = await client.get(artifact_url)
    except Exception as exc:  # noqa: BLE001 - return operator-facing probe evidence.
        return {
            "ok": False,
            "failure_code": "BAMBU_HTTP_ARTIFACT_FETCH_FAILED",
            "message": f"AX4LAB server artifact URL could not be fetched: {exc}",
        }
    content = response.content
    digest = hashlib.sha256(content).hexdigest()
    status_ok = 200 <= response.status_code < 300
    hash_ok = digest == expected_sha256
    return {
        "ok": bool(status_ok and hash_ok),
        "status_code": response.status_code,
        "size_bytes": len(content),
        "sha256": digest,
        "matches_expected_sha256": hash_ok,
        "failure_code": "" if status_ok and hash_ok else (
            "BAMBU_HTTP_ARTIFACT_HASH_MISMATCH" if status_ok else "BAMBU_HTTP_ARTIFACT_FETCH_STATUS_FAILED"
        ),
        "message": (
            "Artifact URL fetched successfully and sha256 matched."
            if status_ok and hash_ok
            else "Artifact URL fetch did not prove that the prepared file is reachable and intact."
        ),
    }


def _selected_printer_autoejection_payload(
    manager: PrinterDeviceBridgeManager,
) -> dict[str, object]:
    status = manager.autoejection_status()
    return {
        "enabled": bool(status.get("enabled", False)),
        "method": status.get("provider", "none"),
        "mode": status.get("status", "not_configured"),
        "requested": bool(status.get("requested", False)),
        "can_run_test": bool(status.get("can_run_test", False)),
        "blockers": status.get("blockers", []),
        "verified_routine_id": status.get("verified_routine_id", ""),
        "pre_eject_vision_profile": status.get("pre_eject_vision_profile", ""),
        "post_eject_vision_profile": status.get("post_eject_vision_profile", ""),
        "require_verified_routine": bool(status.get("require_verified_routine", True)),
        "require_pre_eject_vision": bool(status.get("require_pre_eject_vision", True)),
        "require_post_eject_vision": bool(status.get("require_post_eject_vision", True)),
    }


def _selected_printer_profile_live_gates(
    manager: PrinterDeviceBridgeManager,
) -> dict[str, object]:
    autoejection = manager.autoejection_status()
    return {
        "allow_status": True,
        # Profile load must not imply Bambu upload/start readiness. The live
        # status/SPC routes attach the current MQTT/transfer/start evidence.
        "allow_upload": False,
        "allow_start_print": False,
        "allow_ejection": bool(autoejection.get("enabled", False)),
    }


def bind_printer_profiles(services):
    def _printer_bridge_manager() -> PrinterDeviceBridgeManager:
        """Pin each request to the instance resolved before processing its body."""
        if services._printer_request.get() is not None:
            return services._printer_request.get()
        manager = _load_printer_fleet()
        return manager.for_profile(manager.fleet_selection()[0])

    def _load_printer_fleet():
        cfg = services.load_all_configs(services.RUNTIME_PATHS.runtime_root / "configs", paths=services.RUNTIME_PATHS)
        manager = PrinterDeviceBridgeManager.from_devices_config(cfg.get("devices", {}), repo_root=services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)
        return manager

    def _fleet_editor():
        try:
            return services._printer_bridge_manager()
        except ValueError:
            # A disabled or removed ID must not prevent choosing a replacement.
            return _load_printer_fleet()

    def _bambu_http_public_base_url(request: Request, *, printer_host: str, override: str = "") -> str:
        raw_override = str(override or "").strip().rstrip("/")
        if raw_override:
            parsed = urlparse(raw_override)
            if parsed.scheme not in {"http", "https"} or _host_is_loopback_or_unspecified(parsed.hostname or ""):
                raise HTTPException(status_code=400, detail="BAMBU_HTTP_ARTIFACT_URL_NOT_PRINTER_REACHABLE")
            return raw_override

        local_host = services._detect_printer_reachable_host(printer_host)
        if not local_host:
            req_host = request.url.hostname or ""
            if _host_is_loopback_or_unspecified(req_host):
                raise HTTPException(status_code=400, detail="BAMBU_HTTP_ARTIFACT_HOST_DETECTION_FAILED")
            local_host = req_host
        port = request.url.port
        netloc = f"{local_host}:{port}" if port else local_host
        scheme = request.url.scheme if request.url.scheme in {"http", "https"} else "http"
        return f"{scheme}://{netloc}"

    def _safe_bambu_http_artifact_source(path_value: str) -> Path:
        source = Path(str(path_value or "")).expanduser()
        if not source.is_absolute():
            source = services.resolve_path(source)
        source = source.resolve()
        if not source.exists() or not source.is_file():
            raise HTTPException(status_code=404, detail="BAMBU_HTTP_ARTIFACT_FILE_NOT_FOUND")
        name = source.name.lower()
        allowed = name.endswith((".gcode.3mf", ".3mf", ".gcode"))
        if not allowed:
            raise HTTPException(status_code=400, detail="BAMBU_HTTP_ARTIFACT_UNSUPPORTED_EXTENSION")
        return source

    def _safe_bambu_http_export_path(token: str, filename: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", str(token or "")):
            raise HTTPException(status_code=404, detail="Bambu HTTP artifact not found")
        safe_name = _safe_bambu_http_filename(Path(filename))
        root = services.BAMBU_HTTP_EXPORT_ROOT.resolve()
        path = (root / token / safe_name).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Bambu HTTP artifact path escapes export root") from exc
        return path

    def _bambu_http_export_path_from_remote_path(remote_path: str) -> Path | None:
        """Resolve an AX4LAB-served Bambu artifact URL back to its local export path."""
        parsed = urlparse(str(remote_path or ""))
        path_value = parsed.path if parsed.scheme else str(remote_path or "")
        parts = [unquote(part) for part in str(path_value or "").split("/") if part]
        if len(parts) >= 4 and parts[-4:-2] == ["printer-artifacts", "bambu"]:
            token = parts[-2]
            filename = parts[-1]
            try:
                return _safe_bambu_http_export_path(token, filename)
            except HTTPException:
                return None
        candidate = Path(str(remote_path or "")).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        return None

    def _bambu_bed_clear_publish_evidence(
        *,
        remote_path: str,
        subtask_name: str,
        publish_result: dict[str, object],
        post_publish_state: dict[str, object],
    ) -> dict[str, object]:
        """Build bed-clear evidence references for a just-published autoejection artifact."""
        artifact_path = _bambu_http_export_path_from_remote_path(remote_path)
        manifest = _load_bambu_autoejection_manifest_for_artifact(artifact_path)
        patched_sha = str(manifest.get("patched_sha256") or "")
        if not patched_sha and artifact_path and artifact_path.exists():
            try:
                patched_sha = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
            except OSError:
                patched_sha = ""
        return {
            "remote_path": str(remote_path or ""),
            "subtask_name": str(subtask_name or ""),
            "source_artifact_path": str(manifest.get("source_path") or ""),
            "source_artifact_sha256": str(manifest.get("source_sha256") or ""),
            "patched_artifact_path": str(manifest.get("patched_artifact_path") or artifact_path or ""),
            "patched_artifact_sha256": patched_sha,
            "manifest_path": str(manifest.get("manifest_path") or ""),
            "publish_sequence_id": str(publish_result.get("sequence_id") or ""),
            "publish_topic": str(publish_result.get("topic") or ""),
            "post_publish_status": str(post_publish_state.get("status") or ""),
        }

    def _selected_print_profile(manager: PrinterDeviceBridgeManager) -> dict[str, object]:
        """Return print defaults adapted to the selected printer provider without mutating memory."""
        profile = services.load_print_profile(path=manager.profile_root() / "printer_profile.json")
        selected_profile, _reason = manager.fleet_selection()
        return adapt_print_profile_for_provider(profile, selected_profile.provider)

    def _selected_printer_slicer_payload(
        manager: PrinterDeviceBridgeManager,
    ) -> dict[str, object]:
        return manager.config.slicer.resolved_payload(repo_root=services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)

    return (
        _printer_bridge_manager,
        _fleet_editor,
        _bambu_http_public_base_url,
        _safe_bambu_http_artifact_source,
        _safe_bambu_http_export_path,
        _bambu_bed_clear_publish_evidence,
        _selected_print_profile,
        _selected_printer_slicer_payload,
    )
