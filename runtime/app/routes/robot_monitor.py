"""Robot monitor: AX4LAB web interface."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import quote
from typing import Any
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from utils.lerobot_joint_telemetry import (
    GRASP_OUTCOME_SCHEMA,
    JointTelemetryFileObserver,
    TELEMETRY_SCHEMA,
    TERMINAL_SESSION_STATUSES,
    build_joint_telemetry_batch,
    empty_grasp_outcome_summary,
    finalize_grasp_outcome_artifact,
    session_status_label,
)
from utils.recording_specimen_pose import load_recording_specimen_pose
from app.routes.robot_access import _joint_telemetry_artifacts, _joint_telemetry_public_session
from app.routes.printer_video import _local_monitor_client


def install_robot_monitor(app: FastAPI, services):
    def _robot_monitor_context() -> dict:
        context = services._joint_telemetry_session_context()
        return {
            "reset_at_ms": getattr(services.controller, "telemetry_reset_at_ms", 0),
            "state": services._manipulation_runtime_state(),
            "context": {"session": _joint_telemetry_public_session(context["session"]),
                        "log_path": str(context["log_path"])} if context else None,
        }

    @app.get("/api/monitor-workers/robot")
    async def get_robot_monitor_worker(request: Request) -> dict:
        """Publish read-only context; worker tails logs and builds graph artifacts."""

        if not _local_monitor_client(request):
            return {"ok": True, "isolated": False}
        port = request.url.port or 80
        config = {"origins": [f"http://{host}:{port}" for host in ("127.0.0.1", "localhost", "[::1]")]}
        worker = await asyncio.to_thread(services.monitor_process, "robot", config, paths=services.RUNTIME_PATHS)
        await asyncio.to_thread(worker.update, _robot_monitor_context())
        if services._ROBOT_MONITOR_OWNER is not worker or services._ROBOT_MONITOR_PUBLISHER is None or services._ROBOT_MONITOR_PUBLISHER.done():
            if services._ROBOT_MONITOR_PUBLISHER is not None:
                services._ROBOT_MONITOR_PUBLISHER.cancel()
            services._ROBOT_MONITOR_OWNER = worker
            async def publish():
                while worker.process.poll() is None:
                    try:
                        payload = _robot_monitor_context()
                        await asyncio.to_thread(worker.update, payload)
                    except (OSError, ValueError):
                        break
                    await asyncio.sleep(0.5)
            services._ROBOT_MONITOR_PUBLISHER = asyncio.create_task(publish())
        return {"ok": True, "isolated": True,
                "websocket_url": worker.url("joints").replace("http://", "ws://") + "?sample_format=compact-v1"}

    @app.get("/api/lerobot/joint-telemetry/snapshot")
    async def get_lerobot_joint_telemetry_snapshot() -> dict[str, object]:
        """Return the latest read-only follower/policy sample and terminal artifacts."""

        reset_at_ms = getattr(services.controller, "telemetry_reset_at_ms", 0)
        context = services._joint_telemetry_session_context()
        if context is None:
            return {
                "ok": True,
                "schema": TELEMETRY_SCHEMA,
                "type": "telemetry_state",
                "reset_at_ms": reset_at_ms,
                "status": "idle",
                "session": {},
                "packet": None,
                "artifacts": {},
                "runtime_view": services._manipulation_runtime_view(),
            }
        session = dict(context["session"])
        log_path = Path(context["log_path"])
        observer = JointTelemetryFileObserver(max_initial_samples=1, max_batch_samples=1)
        packets = await asyncio.to_thread(observer.poll, log_path, session)
        status = session_status_label(session.get("status"))
        if status == "idle":
            status = "live" if packets else "waiting"
        artifacts: dict[str, Any] = {}
        if str(session.get("status") or "").upper() in TERMINAL_SESSION_STATUSES:
            artifacts = await asyncio.to_thread(_joint_telemetry_artifacts, log_path, session)
        packet = packets[-1] if packets else None
        return {
            "ok": True,
            "schema": TELEMETRY_SCHEMA,
            "type": "telemetry_snapshot",
            "reset_at_ms": reset_at_ms,
            "status": status,
            "session": _joint_telemetry_public_session(session),
            "packet": packet,
            "artifacts": artifacts,
            "runtime_view": services._manipulation_runtime_view(session, packet, artifacts),
        }

    @app.get("/api/lerobot/grasp-outcomes")
    async def get_lerobot_grasp_outcomes() -> dict[str, object]:
        """Expose deterministic read-only grasp evidence for a separate aggregate card."""

        context = services._joint_telemetry_session_context()
        if context is None:
            return {
                "ok": True,
                "schema": GRASP_OUTCOME_SCHEMA,
                "status": "idle",
                "session": {},
                "attempts": [],
                "summary": empty_grasp_outcome_summary(),
                "artifact_path": "",
                "artifact_url": "",
            }

        session = dict(context["session"])
        log_path = Path(context["log_path"])
        result = await asyncio.to_thread(finalize_grasp_outcome_artifact, log_path, session)
        artifact_path = str(result.get("artifact_path") or "").strip()
        artifact_url = ""
        if artifact_path and Path(artifact_path).is_file():
            artifact_url = f"/api/lerobot/visualization/file?path={quote(artifact_path, safe='')}"
        return {
            "ok": bool(result.get("ok")),
            "schema": str(result.get("schema") or GRASP_OUTCOME_SCHEMA),
            "status": session_status_label(session.get("status")),
            "session": _joint_telemetry_public_session(session),
            "attempts": list(result.get("attempts") or []),
            "grasp_achievement": dict(result.get("grasp_achievement") or {}),
            "summary": dict(result.get("summary") or empty_grasp_outcome_summary()),
            "artifact_path": artifact_path,
            "artifact_url": artifact_url,
        }

    def _recording_active_cam_specimen_pose() -> dict[str, Any]:
        return load_recording_specimen_pose(services.ACTIVE_ROBOT_CAM_LATEST_RESULT_PATH)

    @app.get("/api/lerobot/active-robot-cam/specimen-pose")
    async def get_lerobot_active_robot_cam_specimen_pose() -> dict[str, object]:
        """Expose Recording Active Cam's latest accepted pose without acquiring the camera."""

        return {
            "ok": True,
            "source": "recording_active_robot_cam",
            "server_started_at_ms": max(app.state.specimen_pose_server_started_at_ms, getattr(services.controller, "telemetry_reset_at_ms", 0)),
            "pose": await asyncio.to_thread(services._recording_active_cam_specimen_pose),
        }

    @app.websocket("/ws/lerobot/joint-telemetry")
    async def stream_lerobot_joint_telemetry(websocket: WebSocket) -> None:
        """Stream existing rollout action logs without touching the control process."""

        await websocket.accept()
        observer = JointTelemetryFileObserver(preserve_history=True)
        compact = websocket.query_params.get("sample_format") == "compact-v1"
        active_session_id = ""
        history_sent = False
        last_state_signature = ""
        finalized_sessions: set[str] = set()
        latest_packet: dict[str, Any] | None = None
        try:
            while True:
                reset_at_ms = getattr(services.controller, "telemetry_reset_at_ms", 0)
                context = services._joint_telemetry_session_context()
                if context is None:
                    signature = f"idle:{reset_at_ms}"
                    if signature != last_state_signature:
                        await websocket.send_json(
                            {
                                "ok": True,
                                "schema": TELEMETRY_SCHEMA,
                                "type": "telemetry_state",
                                "reset_at_ms": reset_at_ms,
                                "status": "idle",
                                "session": {},
                                "runtime_view": services._manipulation_runtime_view(),
                            }
                        )
                        last_state_signature = signature
                    await asyncio.sleep(0.05)
                    continue

                session = dict(context["session"])
                log_path = Path(context["log_path"])
                session_id = str(session.get("session_id") or "")
                if session_id != active_session_id:
                    observer.reset()
                    active_session_id = session_id
                    history_sent = False
                    last_state_signature = ""
                    latest_packet = None

                packets = await asyncio.to_thread(observer.poll, log_path, session)
                if packets:
                    latest_packet = packets[-1]
                public_session = _joint_telemetry_public_session(session)
                status = session_status_label(session.get("status"))
                if status == "idle":
                    status = "live" if packets else "waiting"

                if packets or not history_sent:
                    # Bounded messages retain every point; only display detail is shared.
                    batches = ([packets[i:i + 128] for i in range(0, len(packets), 128)] or [[]]) if compact else [packets]
                    for batch in batches:
                        batch_latest = batch[-1] if batch else latest_packet
                        await websocket.send_json(
                            {
                                "ok": True,
                                "schema": TELEMETRY_SCHEMA,
                                "type": "joint_samples" if history_sent else "joint_history",
                                "reset_at_ms": reset_at_ms,
                                "status": status,
                                "session": public_session,
                                **build_joint_telemetry_batch(batch, compact=compact),
                                "runtime_view": services._manipulation_runtime_view(session, batch_latest),
                            }
                        )
                        history_sent = True
                else:
                    signature = f"{session_id}:{status}:{session.get('status', '')}"
                    if signature != last_state_signature:
                        await websocket.send_json(
                            {
                                "ok": True,
                                "schema": TELEMETRY_SCHEMA,
                                "type": "telemetry_state",
                                "reset_at_ms": reset_at_ms,
                                "status": status,
                                "session": public_session,
                                "runtime_view": services._manipulation_runtime_view(session, latest_packet),
                            }
                        )
                        last_state_signature = signature

                terminal = str(session.get("status") or "").upper() in TERMINAL_SESSION_STATUSES
                if terminal and session_id not in finalized_sessions:
                    artifacts = await asyncio.to_thread(_joint_telemetry_artifacts, log_path, session)
                    await websocket.send_json(
                        {
                            "ok": bool(artifacts.get("ok")),
                            "schema": TELEMETRY_SCHEMA,
                            "type": "telemetry_artifacts",
                            "reset_at_ms": reset_at_ms,
                            "status": status,
                            "session": public_session,
                            "artifacts": artifacts,
                            "runtime_view": services._manipulation_runtime_view(session, latest_packet, artifacts),
                        }
                    )
                    finalized_sessions.add(session_id)
                await asyncio.sleep(0.05)
        except (WebSocketDisconnect, RuntimeError):
            return

    return (
        get_lerobot_joint_telemetry_snapshot,
        _recording_active_cam_specimen_pose,
        stream_lerobot_joint_telemetry,
    )
