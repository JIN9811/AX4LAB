"""Operator events: AX4LAB web interface."""

from __future__ import annotations

import re
from fastapi import FastAPI
from app.runtime_requests import RuntimeOperatorEventRequest, GuardianIncidentNoteRequest


def install_operator_events(app: FastAPI, services):
    async def _emit_runtime_operator_event(req: RuntimeOperatorEventRequest, run_id: str | None = None) -> dict[str, object]:
        """Record a frontend operator action as auditable runtime evidence."""
        clean_event_type = re.sub(r"[^a-zA-Z0-9_.:-]+", "_", req.event_type.strip())[:160] or "operator.event"
        payload = dict(req.payload)
        payload.update({
            "action": req.action or clean_event_type,
            "agent_id": req.agent_id,
            "agent": req.agent_id,
            "node_id": req.node_id or req.agent_id,
            "trace_id": req.trace_id,
            "event_key": req.event_key,
            "operator_source": "live_gui",
            "status": "recorded" if req.level != "ERROR" else "failed",
        })
        event = await services.controller.emit_runtime_event(
            event_type=clean_event_type,
            message=req.message or f"Operator action recorded: {req.action or clean_event_type}",
            payload=payload,
            level=req.level,
            run_id=run_id,
        )
        return {"ok": True, "event": event}

    @app.post("/api/runtime/operator-event")
    async def post_runtime_operator_event(req: RuntimeOperatorEventRequest) -> dict[str, object]:
        """Record a Live GUI operator action against the current runtime session."""
        return await _emit_runtime_operator_event(req)

    @app.post("/api/runs/{run_id}/operator-events")
    async def post_runtime_run_operator_event(run_id: str, req: RuntimeOperatorEventRequest) -> dict[str, object]:
        """Record a Live GUI operator action against the addressed active run."""
        services._require_current_run(run_id)
        return await _emit_runtime_operator_event(req, run_id=run_id)

    @app.post("/api/guardian/incidents/{incident_id}/notes")
    async def post_guardian_incident_note(incident_id: str, req: GuardianIncidentNoteRequest) -> dict[str, object]:
        """Attach an operator note to a Guardian incident in the active run."""
        return await services._attach_guardian_incident_note(incident_id, req)

    @app.post("/api/runs/{run_id}/guardian/incidents/{incident_id}/notes")
    async def post_run_guardian_incident_note(run_id: str, incident_id: str, req: GuardianIncidentNoteRequest) -> dict[str, object]:
        """Attach an operator note to a Guardian incident in the addressed active run."""
        services._require_current_run(run_id)
        return await services._attach_guardian_incident_note(incident_id, req, run_id=run_id)
