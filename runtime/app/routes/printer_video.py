"""Printer video: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from device_bridges.bambu_bridge import BambuConnectionMemory, PrinterDeviceBridgeManager
from device_bridges.printer_fleet.instances import LAN
from utils.monitor_process import existing_monitor_process
from app.viewer_shutdown import ViewerStreamResponse


def _sanitize_bambu_video_payload(payload: dict[str, object]) -> dict[str, object]:
    """Remove binary camera frame bytes from JSON API payloads."""
    safe = dict(payload or {})
    if "snapshot_bytes" in safe:
        safe.pop("snapshot_bytes", None)
    video_status = safe.get("video_status")
    if isinstance(video_status, dict):
        safe["video_status"] = {key: value for key, value in video_status.items() if key != "snapshot_bytes"}
    return safe


_BAMBU_VIDEO_PROCESS_LOCK = threading.Lock()


_BAMBU_VIDEO_STREAM_PROCESSES: set[subprocess.Popen] = set()


def _terminate_bambu_video_process(process: subprocess.Popen, *, timeout_sec: float = 2.0) -> None:
    """Terminate one registered Bambu ffmpeg stream process."""
    with _BAMBU_VIDEO_PROCESS_LOCK:
        _BAMBU_VIDEO_STREAM_PROCESSES.discard(process)
    try:
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=timeout_sec)
    except Exception:
        pass


def _is_bambu_mjpeg_ffmpeg_cmdline(cmdline: str) -> bool:
    """Return true for AX4LAB-created long-lived Bambu MJPEG proxy processes."""
    return (
        "ffmpeg" in cmdline
        and "/streaming/live/1" in cmdline
        and "mpjpeg" in cmdline
        and "rtsps://" in cmdline
    )


def _selected_bambu_video_connection(manager: PrinterDeviceBridgeManager) -> tuple[str, str]:
    """Return selected Bambu host/access-code for local video proxy routes."""
    selected_profile, _reason = manager.fleet_selection()
    if selected_profile.protocol != LAN:
        raise HTTPException(status_code=400, detail="BAMBU_VIDEO_STREAM_REQUIRES_BAMBU_PROFILE")
    memory = BambuConnectionMemory(selected_profile.connection_memory_path)
    raw_connection = memory.load()
    raw_auth = raw_connection.get("auth") if isinstance(raw_connection.get("auth"), dict) else {}
    host = str(raw_connection.get("host") or "").strip()
    access_code = str(raw_auth.get("access_code") or "")
    if not host or not access_code:
        raise HTTPException(status_code=400, detail="BAMBU_VIDEO_CONNECTION_INFO_INCOMPLETE")
    return host, access_code


def _bambu_video_config(manager: PrinterDeviceBridgeManager) -> dict:
    """Prepare decoder configuration without starting it in the control process."""
    host, access_code = _selected_bambu_video_connection(manager)
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        raise HTTPException(status_code=503, detail="BAMBU_VIDEO_PROXY_FFMPEG_MISSING")

    stream_url = f"rtsps://bblp:{quote(access_code, safe='')}@{host}:{manager.config.video.rtsps_port}/streaming/live/1"
    command = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-rtsp_transport",
        "tcp",
        "-i",
        stream_url,
        "-an",
        "-vf",
        "fps=30,scale=960:-1",
        "-q:v",
        "5",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-",
    ]
    # LAN RTSPS negotiation + the first keyframe can exceed the old one-shot
    # six-second budget. Waiting happens off-loop and subsequent reads are warm.
    return {"command": command, "timeout": max(60.0, float(manager.config.video.timeout_sec) + 3.0)}


def _local_monitor_client(request: Request) -> bool:
    # A remote browser cannot reach the server's loopback port. Retain its
    # existing same-origin route, and never expose a controller replica.
    return (os.environ.get("ATR_MONITOR_WORKERS", "1") != "0"
            and request.client is not None
            and request.client.host in {"127.0.0.1", "::1"}
            and request.url.hostname in {"127.0.0.1", "localhost", "::1"}
            and request.url.scheme == "http")


def install_printer_video(app: FastAPI, services):
    def _cleanup_orphan_bambu_video_ffmpeg() -> None:
        """Clean old AX4LAB Bambu video proxies left after browser/server disconnects."""
        proc_root = Path("/proc")
        if not proc_root.exists():
            return
        current_pid = os.getpid()
        for cmdline_path in proc_root.glob("[0-9]*/cmdline"):
            try:
                pid = int(cmdline_path.parent.name)
            except ValueError:
                continue
            if pid == current_pid:
                continue
            try:
                raw = cmdline_path.read_bytes()
            except OSError:
                continue
            cmdline = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace")
            if not _is_bambu_mjpeg_ffmpeg_cmdline(cmdline):
                continue
            # The original ATR server may be running alongside this checkout.
            # Never infer ownership from a common camera URL/ffmpeg command alone.
            try:
                process_cwd = (cmdline_path.parent / "cwd").resolve(strict=True)
            except OSError:
                continue
            if process_cwd != services.RUNTIME_PATHS.runtime_root.resolve():
                continue
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                continue
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if not (proc_root / str(pid)).exists():
                    break
                time.sleep(0.05)
            if (proc_root / str(pid)).exists():
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

    def _cleanup_bambu_video_stream_processes(*, include_orphans: bool = False) -> None:
        """Terminate registered Bambu video proxies and optionally old orphan proxies."""
        with _BAMBU_VIDEO_PROCESS_LOCK:
            processes = list(_BAMBU_VIDEO_STREAM_PROCESSES)
        for process in processes:
            _terminate_bambu_video_process(process)
        if include_orphans:
            _cleanup_orphan_bambu_video_ffmpeg()

    def _shared_bambu_video(manager: PrinterDeviceBridgeManager):
        config = services._bambu_video_config(manager)
        return services.shared_video(config["command"], config["timeout"])

    def _capture_bambu_video_frame_bytes(manager: PrinterDeviceBridgeManager) -> bytes:
        try:
            worker = existing_monitor_process("video", paths=services.RUNTIME_PATHS)
            if worker is not None and worker.config == services._bambu_video_config(manager):
                # GUI/evidence snapshots share the already-open worker decoder.
                # Otherwise the printer would get a second concurrent RTSPS reader.
                from urllib.request import urlopen
                from urllib.error import URLError
                try:
                    with urlopen(worker.url("frame.jpg"), timeout=worker.config["timeout"] + 3) as response:
                        return response.read(4 * 1024 * 1024)
                except URLError as exc:
                    raise RuntimeError("BAMBU_VIDEO_WORKER_UNAVAILABLE") from exc
            return services._shared_bambu_video(manager).read()[1]
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="BAMBU_VIDEO_FRAME_TIMEOUT") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail="BAMBU_VIDEO_FRAME_CAPTURE_FAILED") from exc

    @app.get("/api/printer/video-frame.jpg")
    async def get_printer_video_frame(assigned: bool = False, profile_id: str | None = None) -> Response:
        """Return one Bambu camera frame as JPEG for reliable browser preview cards."""
        manager, _ = await asyncio.to_thread(services._pinned_monitor, assigned, profile_id)
        frame_bytes = await asyncio.to_thread(services._capture_bambu_video_frame_bytes, manager)
        return Response(
            content=frame_bytes,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    @app.get("/api/printer/video-stream.mjpeg")
    async def get_printer_video_stream(request: Request, assigned: bool = False,
                                       profile_id: str | None = None) -> StreamingResponse:
        """Proxy selected Bambu RTSPS live view as MJPEG for the browser device panel."""
        manager, _ = await asyncio.to_thread(services._pinned_monitor, assigned, profile_id)
        if _local_monitor_client(request):
            from fastapi.responses import RedirectResponse
            config = await asyncio.to_thread(services._bambu_video_config, manager)
            worker = await asyncio.to_thread(services.monitor_process, "video", config, paths=services.RUNTIME_PATHS)
            return RedirectResponse(worker.url("stream.mjpeg"), status_code=307,
                                    headers={"Cache-Control": "no-store"})
        video = await asyncio.to_thread(services._shared_bambu_video, manager)

        async def iter_mjpeg() -> object:
            sequence = 0
            while not await request.is_disconnected():
                try:
                    sequence, frame = await asyncio.to_thread(video.read, sequence)
                except (TimeoutError, RuntimeError):
                    break
                yield (b"--ffmpeg\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(frame)).encode() + b"\r\n\r\n" + frame + b"\r\n")

        return ViewerStreamResponse(iter_mjpeg(), media_type="multipart/x-mixed-replace; boundary=ffmpeg")

    return (
        _cleanup_orphan_bambu_video_ffmpeg,
        _cleanup_bambu_video_stream_processes,
        _shared_bambu_video,
        _capture_bambu_video_frame_bytes,
        get_printer_video_frame,
        get_printer_video_stream,
    )
