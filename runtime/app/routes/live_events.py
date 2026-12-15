"""Live events: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from utils.ids import make_event_id
from app.viewer_shutdown import ViewerStreamResponse
from app import session_context


_PACKAGE_EVENT_TYPE_ALIASES = {
    "run.created": "run_started",
    "run_safe_stop": "safe_stop_triggered",
    "graph.compiled": "graph_compiled",
    "graph_version_saved": "graph_version_saved",
    "tool_call_completed": "tool_call_completed",
    "handoff_created": "handoff_created",
    "agent_question": "agent_question",
    "user_reply": "user_reply",
    "approval.requested": "approval_requested",
}


def _package_runtime_event_type(event: dict[str, object]) -> str:
    """Return the package-level RuntimeEventType while preserving internal event names elsewhere."""
    raw_type = str(event.get("event_type") or event.get("type") or "runtime.event")
    if raw_type == "approval.resolved":
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        decision = str(payload.get("decision") or "").lower()
        if decision == "approved":
            return "approval_granted"
        if decision in {"rejected", "cancelled", "canceled"}:
            return "approval_rejected"
        return "approval_resolved"
    if raw_type in _PACKAGE_EVENT_TYPE_ALIASES:
        return _PACKAGE_EVENT_TYPE_ALIASES[raw_type]
    return re.sub(r"[^a-zA-Z0-9]+", "_", raw_type).strip("_").lower() or "runtime_event"


def _package_runtime_event(event: dict[str, object]) -> dict[str, object]:
    """Normalize an internal runtime event for the imported Live GUI package contract."""
    normalized = dict(event)
    payload = dict(event.get("payload") or {}) if isinstance(event.get("payload"), dict) else {}
    state = event.get("state") if isinstance(event.get("state"), dict) else {}
    package_type = _package_runtime_event_type(event)
    internal_type = str(event.get("event_type") or event.get("type") or package_type)
    artifact_ids = event.get("artifact_ids") or payload.get("artifact_ids") or payload.get("artifacts") or []
    if isinstance(artifact_ids, dict):
        artifact_ids = [artifact_ids.get("artifact_id") or artifact_ids.get("id") or artifact_ids.get("path") or artifact_ids.get("url") or ""]
    if not isinstance(artifact_ids, list):
        artifact_ids = [artifact_ids]
    unread_targets = event.get("unread_targets") or payload.get("unread_targets") or []
    if isinstance(unread_targets, str):
        unread_targets = [unread_targets]
    if not isinstance(unread_targets, list):
        unread_targets = []
    normalized.update({
        "event_type": internal_type,
        "event_type_internal": internal_type,
        "type": package_type,
        "timestamp": event.get("timestamp") or event.get("ts") or datetime.now(timezone.utc).isoformat(),
        "stage": event.get("stage") or payload.get("stage") or event.get("timestamp_stage") or state.get("stage", ""),
        "agent_id": event.get("agent_id") or payload.get("agent_id") or payload.get("agent") or event.get("agent") or "",
        "graph_id": event.get("graph_id") or payload.get("graph_id") or "atr_closed_loop",
        "graph_version": event.get("graph_version") or payload.get("graph_version") or payload.get("version_id") or payload.get("graph_hash") or "",
        "severity": str(event.get("severity") or event.get("level") or "info").lower(),
        "artifact_ids": [str(item) for item in artifact_ids if str(item)],
        "unread_targets": [str(item) for item in unread_targets if str(item)],
    })
    return normalized


def install_live_events(app: FastAPI, services):
    @app.get("/api/events/recent")
    async def get_recent_events() -> dict[str, object]:
        """Return recent buffered events."""
        return {"events": services.controller.recent_events()}

    @app.get("/api/events/stream")
    async def stream_events() -> StreamingResponse:
        """SSE for live GUI updates, not durable cursor replay."""
        queue = services.controller.subscribe()

        def sse_payload(event: dict[str, object]) -> str:
            payload = json.dumps(event, ensure_ascii=True)
            return f"event: update\ndata: {payload}\n\n"

        async def generator():
            try:
                yield sse_payload(
                    {
                        "event_id": make_event_id(),
                        "event_type": "stream.connected",
                        "level": "INFO",
                        "message": "Runtime event stream connected",
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "payload": {"heartbeat_interval_s": 15},
                    }
                )
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        event = {
                            "event_id": make_event_id(),
                            "event_type": "stream.heartbeat",
                            "level": "INFO",
                            "message": "Runtime event stream heartbeat",
                            "ts": datetime.now(timezone.utc).isoformat(),
                            "payload": {"heartbeat": True},
                        }
                    yield sse_payload(event)
            except asyncio.CancelledError:
                raise
            finally:
                services.controller.unsubscribe(queue)

        return ViewerStreamResponse(generator(), media_type="text/event-stream")

    @app.get("/api/runtime/events")
    async def stream_runtime_events_compat() -> StreamingResponse:
        """Compatibility SSE stream using the imported package runtime event contract."""
        queue = services.controller.subscribe()

        def sse_payload(event: dict[str, object]) -> str:
            payload = json.dumps(_package_runtime_event(event), ensure_ascii=True)
            return f"event: update\ndata: {payload}\n\n"

        async def generator():
            try:
                yield sse_payload(
                    {
                        "event_id": make_event_id(),
                        "event_type": "stream.connected",
                        "level": "INFO",
                        "message": "Runtime event stream connected",
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "payload": {"heartbeat_interval_s": 15},
                    }
                )
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        event = {
                            "event_id": make_event_id(),
                            "event_type": "stream.heartbeat",
                            "level": "INFO",
                            "message": "Runtime event stream heartbeat",
                            "ts": datetime.now(timezone.utc).isoformat(),
                            "payload": {"heartbeat": True},
                        }
                    yield sse_payload(event)
            except asyncio.CancelledError:
                raise
            finally:
                services.controller.unsubscribe(queue)

        return ViewerStreamResponse(generator(), media_type="text/event-stream")

    @app.get("/api/planning/session")
    async def get_planning_session(session_id: str | None = None, run_id: str | None = None, evidence_context: bool = False) -> dict[str, object]:
        """Return planning conversation state without starting hardware."""
        if evidence_context:
            return JSONResponse(session_context.inspect(services.controller, session_id, run_id), headers={"Cache-Control": "no-store"})
        services.controller.restore_live_research(session_id)
        return services.controller.planning_snapshot(session_id=session_id)

    return get_planning_session
