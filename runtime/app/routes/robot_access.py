"""Robot access: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from typing import Any
from fastapi import HTTPException
from device_bridges.lerobot_bridge import LeRobotBridge, LeRobotBridgeConfig
from utils.lerobot_joint_telemetry import TERMINAL_SESSION_STATUSES, finalize_policy_tracking_artifacts
from utils.manipulation_runtime_view import build_manipulation_runtime_view


def _joint_telemetry_public_session(session: dict[str, Any]) -> dict[str, Any]:
    """Keep WebSocket status packets compact and free of command previews."""

    keys = (
        "session_id",
        "workflow",
        "status",
        "mode",
        "profile_id",
        "policy_type",
        "policy_path",
        "policy_checkpoint_path",
        "created_at",
    )
    return {key: session[key] for key in keys if session.get(key) not in (None, "")}


def _joint_telemetry_artifacts(log_path: Path, session: dict[str, Any]) -> dict[str, Any]:
    """Finalize policy-tracking evidence and expose allowed local file URLs."""

    artifacts = finalize_policy_tracking_artifacts(log_path, session)
    if not artifacts.get("ok"):
        return artifacts
    for path_key in (
        "plot_png_path",
        "summary_json_path",
        "raw_jsonl_path",
        "raw_csv_path",
        "grasp_outcomes_path",
    ):
        value = str(artifacts.get(path_key) or "").strip()
        if not value or not Path(value).is_file():
            continue
        url_key = path_key.removesuffix("_path") + "_url"
        artifacts[url_key] = f"/api/lerobot/visualization/file?path={quote(value, safe='')}"
    return artifacts


def project_manipulation_state(state) -> dict[str, Any]:
    """Return only state fields needed by the read-only manipulation dashboard."""

    metadata = state.run_metadata if isinstance(state.run_metadata, dict) else {}
    return {
        "run_id": state.run_id,
        "stage": state.stage.value,
        "safe_stop_requested": state.safe_stop_requested,
        "emergency_stop_requested": state.emergency_stop_requested,
        "task_progress_projection_version": 1,
        "run_metadata": {
            key: metadata[key]
            for key in ("manipulation_report", "robot_task_result", "manipulation_task_progress",
                        "initial_manipulation_execution", "manipulation_execution", "utm_clear_execution")
            if isinstance(metadata.get(key), dict)
        },
    }


def bind_robot_access(services):
    def _registered_lerobot_bridge() -> LeRobotBridge | None:
        """Return the LeRobot bridge owned by the backend ToolRegistry when available."""
        resource_getter = getattr(services.controller._deps.agent_context.tools, "resource", None)
        if callable(resource_getter):
            bridge = resource_getter("lerobot.bridge")
            if isinstance(bridge, LeRobotBridge):
                return bridge
        return None

    def _lerobot_bridge() -> LeRobotBridge:
        """Return the shared LeRobot bridge used by registered backend tools."""

        if services._LEROBOT_BRIDGE is not None:
            return services._LEROBOT_BRIDGE
        bridge = services._registered_lerobot_bridge()
        if bridge is not None:
            return bridge
        config_path = services.RUNTIME_PATHS.runtime_root / "configs/lerobot.yaml"
        try:
            config_mtime_ns = config_path.stat().st_mtime_ns
        except OSError:
            config_mtime_ns = -1
        if services._LEROBOT_BRIDGE is None or config_mtime_ns != services._LEROBOT_CONFIG_MTIME_NS:
            cfg = services.load_all_configs(services.RUNTIME_PATHS.runtime_root / "configs", paths=services.RUNTIME_PATHS)
            config = LeRobotBridgeConfig.from_config(cfg.get("lerobot", {}), repo_root=services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)
            config.artifact_run_root = services.RUNTIME_PATHS.run_root
            services._LEROBOT_BRIDGE = LeRobotBridge(config)
            services._LEROBOT_CONFIG_MTIME_NS = config_mtime_ns
        return services._LEROBOT_BRIDGE

    def _joint_telemetry_session_context() -> dict[str, Any] | None:
        """Select the current rollout log without opening robot or camera devices."""

        reset_at_ms = getattr(services.controller, "telemetry_reset_at_ms", 0)
        sessions: list[dict[str, Any]] = []
        session_log_paths: dict[str, Path] = {}
        seen_sessions: set[str] = set()
        seen_bridges: set[int] = set()
        for bridge in (services._lerobot_bridge(), services._registered_lerobot_bridge()):
            if bridge is None or id(bridge) in seen_bridges:
                continue
            seen_bridges.add(id(bridge))
            try:
                recent = bridge.sessions_recent()
            except Exception:
                continue
            for raw_session in recent:
                if not isinstance(raw_session, dict) or str(raw_session.get("workflow") or "") != "rollout":
                    continue
                if reset_at_ms:
                    try:
                        created_ms = datetime.fromisoformat(str(raw_session.get("created_at") or "").replace("Z", "+00:00")).timestamp() * 1000
                    except (ValueError, TypeError):
                        continue
                    if created_ms <= reset_at_ms:
                        continue
                session_id = str(raw_session.get("session_id") or "").strip()
                if not session_id or session_id in seen_sessions:
                    continue
                seen_sessions.add(session_id)
                sessions.append(dict(raw_session))
                if re.fullmatch(r"[A-Za-z0-9_.-]+", session_id):
                    log_directory = getattr(bridge, "_omx_action_log_dir", None)
                    if callable(log_directory):
                        session_log_paths[session_id] = log_directory(session_id) / "motor_events.jsonl"
        if not sessions:
            return None

        active = [
            session
            for session in sessions
            if str(session.get("status") or "").upper() not in TERMINAL_SESSION_STATUSES
        ]
        selected = max(
            active or sessions,
            key=lambda session: (
                str(session.get("created_at") or session.get("updated_at") or ""),
                str(session.get("session_id") or ""),
            ),
        )
        session_id = str(selected.get("session_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", session_id):
            return None
        from utils.rollout_artifact_stream import resolve_rollout_log
        return {
            "session": selected,
            "log_path": session_log_paths.get(session_id) or resolve_rollout_log(services.LEROBOT_ACTION_LOG_ROOT / session_id) / "motor_events.jsonl",
        }

    def _manipulation_runtime_state() -> dict[str, Any]:
        return project_manipulation_state(services.controller._state)

    def _manipulation_runtime_view(
        session: dict[str, Any] | None = None,
        packet: dict[str, Any] | None = None,
        artifacts: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return build_manipulation_runtime_view(
            session=session or {},
            state=_manipulation_runtime_state(),
            packet=packet,
            artifacts=artifacts or {},
        )

    async def _publish_lerobot_result(result: dict[str, object]) -> dict[str, object]:
        """Broadcast LeRobot tool results into the shared runtime event stream."""
        await services.controller.emit_lerobot_result(result)
        return result

    async def _call_lerobot_backend_tool(tool_name: str, payload: dict[str, object], *, publish: bool = True) -> dict[str, object]:
        """Call LeRobot through the backend ToolRegistry so device queues and guards apply."""
        from experiments.workcell import Workcell
        manual = tool_name.rsplit(".", 1)[0] in {
            "lerobot.teleoperate", "lerobot.record", "lerobot.rollout", "lerobot.replay"}
        entry = None
        if manual and tool_name.endswith(".start") and "live" in (payload.get("runtime_mode"), payload.get("mode")):
            cell, entry = services._check_manual_entry(tool_name, payload, reserve=True)
        try:
            result = await asyncio.to_thread(services.controller._deps.agent_context.tools.call, tool_name, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if entry:
            cell.record_manual(entry, result)
            if result.get("native_rebot") and result.get("session_id") and result.get("status") == "RUNNING":
                bridge = services._registered_lerobot_bridge()
                if bridge is not None:
                    status_action = tool_name.rsplit(".", 1)[0] + ".status"
                    bridge.on_native_exit(result["session_id"], lambda done: cell.observe_manual(status_action, done))
        elif manual and tool_name.endswith((".status", ".stop", ".control")):
            Workcell(services.RUNTIME_PATHS.memory_root).observe_manual(tool_name, result)
        if publish:
            return await services._publish_lerobot_result(result)
        return result

    return (
        _registered_lerobot_bridge,
        _lerobot_bridge,
        _joint_telemetry_session_context,
        _manipulation_runtime_state,
        _manipulation_runtime_view,
        _publish_lerobot_result,
        _call_lerobot_backend_tool,
    )
