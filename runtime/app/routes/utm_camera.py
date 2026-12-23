"""Utm camera: AX4LAB web interface."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from threading import Lock
from typing import AsyncIterator
from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse
from app.viewer_shutdown import ViewerStreamResponse
from app.runtime_requests import RuntimeBridgeActionSaveRequest
from app.routes.printer_video import _local_monitor_client
from app.settings_lab import CAMERA_LOCK, register_camera
from device_bridges.camera_vision.utm_runtime_bridge import runtime_probe_result


def install_utm_camera(app: FastAPI, services):
    commands = Lock()

    async def camera_command(operation, *args):
        # Serialise mutations and the direct camera probe even if a request is
        # cancelled while its worker is still using the camera. Keep the ASGI
        # loop free to deliver run progress, including during ROS teardown.
        def invoke():
            with commands:
                return operation(*args)

        return await asyncio.to_thread(invoke)

    @app.get("/api/equipment/utm-runtime/status")
    async def get_utm_runtime_status() -> dict[str, object]:
        """Return the managed UTM ROS Vision runtime process status."""
        return await asyncio.to_thread(services._utm_runtime_bridge().status)

    @app.get("/api/vision/specimen-pose/status")
    async def get_specimen_pose_tracker_status() -> dict[str, object]:
        """Return D455F one-shot specimen pose tracker lease and last-pose status."""
        return await asyncio.to_thread(services._specimen_pose_tracker_bridge().status)

    @app.post("/api/vision/specimen-pose/snapshot")
    async def post_specimen_pose_snapshot(payload: dict[str, object]) -> dict[str, object]:
        """Run one specimen pose snapshot or deterministic test-mode virtual pose."""
        return await asyncio.to_thread(services._specimen_pose_tracker_bridge().snapshot, payload)

    @app.post("/api/vision/specimen-pose/release")
    async def post_specimen_pose_release(payload: dict[str, object]) -> dict[str, object]:
        """Return D455F ownership to the VLA route after specimen pose tracking."""
        return await asyncio.to_thread(services._specimen_pose_tracker_bridge().release, payload)

    @app.post("/api/equipment/utm-runtime/start")
    async def start_utm_runtime() -> dict[str, object]:
        """Start the managed UTM ROS Vision runtime."""
        return await camera_command(services._utm_runtime_bridge().start)

    @app.post("/api/equipment/utm-runtime/stop")
    async def stop_utm_runtime() -> dict[str, object]:
        """Stop the managed UTM ROS Vision runtime."""
        return await camera_command(services._utm_runtime_bridge().stop)

    @app.post("/api/equipment/utm-runtime/probe")
    async def probe_utm_runtime() -> dict[str, object]:
        """Probe ROS availability, cloned UTM files, topics, and graph evidence."""
        return await asyncio.to_thread(services._utm_runtime_bridge().probe)

    @app.get("/api/equipment/utm-runtime/graph")
    async def get_utm_runtime_graph(previous_hash: str = "") -> dict[str, object]:
        """Return expected UTM RQT-like graph plus actual ROS graph overlay."""
        return await asyncio.to_thread(services._utm_runtime_bridge().graph, previous_hash=previous_hash)

    @app.get("/api/equipment/utm-runtime/frame")
    async def get_utm_runtime_frame() -> dict[str, object]:
        """Return UTM image frame availability metadata for GUI panels."""
        return await asyncio.to_thread(services._utm_runtime_bridge().frame)

    @app.get("/api/equipment/utm-runtime/frame-stream.mjpeg")
    async def get_utm_runtime_frame_stream(request: Request, topic: str = "", fps: float | None = None) -> StreamingResponse:
        """Stream UTM image evidence as browser-consumable MJPEG at the configured GUI FPS."""
        from fastapi.responses import RedirectResponse
        if _local_monitor_client(request):
            try:
                url = await asyncio.to_thread(services._utm_runtime_bridge().frame_stream_url, topic=topic, fps=fps)
                if url:
                    return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})
                return Response(status_code=204)
            except (OSError, ValueError, RuntimeError, TimeoutError):
                # Preview worker startup failure may fall back, never affect capture.
                pass
        sentinel = object()
        source = iter(services._utm_runtime_bridge().frame_stream(topic=topic, fps=fps))

        def next_chunk() -> bytes | object:
            try:
                return next(source)
            except StopIteration:
                return sentinel

        async def iter_mjpeg() -> AsyncIterator[bytes]:
            next_task: asyncio.Task[bytes | object] | None = None
            try:
                while not await request.is_disconnected():
                    next_task = asyncio.create_task(asyncio.to_thread(next_chunk))
                    chunk = await asyncio.shield(next_task)
                    next_task = None
                    if chunk is sentinel:
                        break
                    yield chunk  # type: ignore[misc]
                    await asyncio.sleep(0)
            except asyncio.CancelledError:
                return
            finally:
                if next_task is not None and not next_task.done():
                    try:
                        await next_task
                    except Exception:
                        pass
                close = getattr(source, "close", None)
                if callable(close):
                    close()

        return ViewerStreamResponse(
            iter_mjpeg(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/equipment/utm-runtime/frame-stream/status")
    async def get_utm_runtime_frame_stream_status(
        topic: str = "",
        fps: float | None = None,
        quality: int = 82,
    ) -> dict[str, object]:
        """Return rolling delivery statistics for the shared GUI MJPEG worker."""
        return await asyncio.to_thread(services._utm_runtime_bridge().frame_stream_status, topic=topic, fps=fps, quality=quality)

    @app.get("/api/equipment/utm-runtime/camera-config")
    async def get_utm_runtime_camera_config() -> dict[str, object]:
        """Return persisted Camera settings used by the UTM Vision runtime."""
        return await asyncio.to_thread(services._utm_runtime_bridge().camera_config)

    @app.post("/api/equipment/utm-runtime/camera-config")
    async def post_utm_runtime_camera_config(request: Request) -> dict[str, object]:
        """Persist Camera settings without changing devices.yaml."""
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        bridge = services._utm_runtime_bridge()

        def save_config():
            with CAMERA_LOCK:
                return bridge.update_camera_config(payload if isinstance(payload, dict) else {})

        return await camera_command(save_config)

    register_camera(app, services)

    @app.get("/api/equipment/utm-runtime/camera/devices")
    async def get_utm_runtime_camera_devices() -> dict[str, object]:
        """Return V4L2 Camera candidates discovered without opening streams."""
        return await asyncio.to_thread(services._utm_runtime_bridge().discover_camera_devices)

    @app.post("/api/equipment/utm-runtime/camera/probe")
    async def post_utm_runtime_camera_probe() -> dict[str, object]:
        """Run the pre-start Camera/UTM check and return config, device, graph, and frame evidence."""
        return await camera_command(probe_camera, services._utm_runtime_bridge())

    def probe_camera(bridge):
        config = bridge.camera_config()
        devices = bridge.discover_camera_devices()
        runtime_status = bridge.status()
        graph = bridge.graph()
        runtime_probe = runtime_probe_result(runtime_status, graph)
        if runtime_status.get("ok") is not True:
            frame = {"ok": False, "frame_available": False, "failure_code": runtime_probe["failure_code"]}
        elif runtime_status.get("status") == "running":
            frame = bridge.frame()
        else:
            frame = bridge.camera_direct_frame()
        ok = bool(devices.get("ok")) and bool(runtime_probe.get("ok"))
        if not bool(frame.get("ok")) and frame.get("failure_code"):
            ok = False
        return {
            "ok": ok,
            "tool": "utm.camera.pre_start_check",
            "config": config,
            "devices": devices,
            "runtime_probe": runtime_probe,
            "graph": graph,
            "frame": frame,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    @app.post("/api/equipment/utm-runtime/camera/cleanup")
    async def post_utm_runtime_camera_cleanup() -> dict[str, object]:
        """Release stale UTM ROS processes and selected Camera device holders."""
        return await camera_command(services._utm_runtime_bridge().cleanup_ports)

    @app.post("/api/equipment/utm-runtime/camera/apply")
    async def post_utm_runtime_camera_apply(request: Request) -> dict[str, object]:
        """Apply and persist the selected Camera profile for the UTM runtime."""
        return await post_utm_runtime_camera_config(request)

    @app.post("/api/equipment/utm-runtime/camera/calibrate/start")
    async def post_utm_runtime_camera_calibrate_start(request: Request) -> dict[str, object]:
        """Start the ROS camera_calibration GUI for checkerboard calibration."""
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        return await camera_command(services._utm_runtime_bridge().start_calibration, payload if isinstance(payload, dict) else {})

    @app.post("/api/equipment/utm-runtime/camera/calibrate/stop")
    async def post_utm_runtime_camera_calibrate_stop() -> dict[str, object]:
        """Stop the ROS camera_calibration GUI."""
        return await camera_command(services._utm_runtime_bridge().stop_calibration)

    @app.get("/api/equipment/utm-runtime/camera/calibrate/status")
    async def get_utm_runtime_camera_calibrate_status() -> dict[str, object]:
        """Return camera_calibration GUI process status."""
        return await asyncio.to_thread(services._utm_runtime_bridge().calibration_status)

    @app.post("/api/bridges/{bridge_id}/actions")
    async def save_runtime_bridge_action_descriptor(bridge_id: str, req: RuntimeBridgeActionSaveRequest) -> dict[str, object]:
        """Save a graph-backed bridge action descriptor without executing hardware."""
        return services._save_runtime_bridge_action_descriptor(bridge_id, req)

    return get_utm_runtime_frame_stream
