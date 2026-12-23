"""Run evidence: AX4LAB web interface."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from fastapi import HTTPException
from graphs import HandlerRegistry
from graphs import review_catalog
from utils.ids import make_event_id
from app.runtime_requests import GuardianIncidentNoteRequest


def _approval_id_from_event(event: dict[str, Any]) -> str:
    """Return the stable approval id associated with one approval event."""
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    return str(payload.get("approval_id") or payload.get("id") or event.get("event_id") or "")


def bind_run_evidence(services):
    def _require_current_run(run_id: str) -> None:
        """Ensure a mutating run command targets the active run."""
        current = services._current_run_id()
        if run_id != current:
            raise HTTPException(status_code=404, detail=f"Unknown active run_id={run_id}")

    async def _attach_guardian_incident_note(incident_id: str, req: GuardianIncidentNoteRequest, *, run_id: str | None = None) -> dict[str, object]:
        """Attach an operator note to one Guardian incident and emit auditable evidence."""
        clean_incident_id = str(incident_id or "").strip()
        if not clean_incident_id:
            raise HTTPException(status_code=400, detail="incident_id cannot be empty")
        note_text = str(req.note or "").strip()
        if not note_text:
            raise HTTPException(status_code=400, detail="note cannot be empty")
        effective_run_id = run_id or services._current_run_id()
        note_record = {
            "schema": "guardian_incident_note.v1",
            "note_id": make_event_id().replace("evt-", "guardian-note-", 1),
            "incident_id": clean_incident_id,
            "run_id": effective_run_id,
            "operator": req.operator or "operator",
            "source": req.source or "live_gui",
            "note": note_text,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        metadata = services.controller._state.run_metadata
        notes = metadata.setdefault("guardian_incident_notes", [])
        if not isinstance(notes, list):
            notes = []
            metadata["guardian_incident_notes"] = notes
        notes.append(note_record)
        del notes[:-200]

        matched = False
        incidents = metadata.get("incident_records") if isinstance(metadata.get("incident_records"), list) else []
        for incident in incidents:
            if not isinstance(incident, dict):
                continue
            if str(incident.get("incident_id") or incident.get("id") or "") != clean_incident_id:
                continue
            incident_notes = incident.setdefault("operator_notes", [])
            if not isinstance(incident_notes, list):
                incident_notes = []
                incident["operator_notes"] = incident_notes
            incident_notes.append(note_record)
            incident["last_operator_note_at"] = note_record["created_at"]
            matched = True
            break

        try:
            services.controller._append_guardian_event(note_record)
        except Exception:
            pass
        event = await services.controller.emit_runtime_event(
            event_type="operator.guardian.incident_note_attached",
            message=f"Guardian incident note attached: {clean_incident_id}",
            payload={
                "agent": "guardian_agent",
                "agent_id": "guardian",
                "node_id": "guardian",
                "status": "recorded",
                "incident_id": clean_incident_id,
                "note_id": note_record["note_id"],
                "matched_incident": matched,
                "guardian_incident_note": note_record,
            },
            level="INFO",
            run_id=effective_run_id,
        )
        return {"ok": True, "matched_incident": matched, "note": note_record, "event": event}

    def _approval_events_for_run(run_id: str) -> dict[str, list[dict[str, object]]]:
        """Build pending/resolved approval queues from buffered runtime events."""
        if run_id == services._current_run_id():
            from orchestrator.approval_binding import approval_queue
            metadata = services.controller._state.run_metadata
            return {**approval_queue(metadata.get("runtime_approvals", {})),
                    "reviewed_route": metadata.get("module_approval_route")}
        events = [event for event in services.controller.recent_events() if event.get("run_id") == run_id]
        requested: list[dict[str, Any]] = []
        resolved: dict[str, dict[str, Any]] = {}
        for event in events:
            event_type = str(event.get("type") or event.get("event_type") or "")
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            is_request = (
                event_type == "approval.requested"
                or bool(payload.get("requires_human_approval"))
                or bool(payload.get("requires_approval"))
                or str(payload.get("status") or "") == "waiting_approval"
            )
            if is_request:
                requested.append(event)
            if event_type == "approval.resolved":
                approval_id = _approval_id_from_event(event)
                if approval_id:
                    resolved[approval_id] = event
        approvals: list[dict[str, object]] = []
        for event in requested:
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            approval_id = _approval_id_from_event(event)
            resolved_event = resolved.get(approval_id)
            approvals.append(
                {
                    "approval_id": approval_id,
                    "status": "resolved" if resolved_event else "pending",
                    "title": payload.get("title") or event.get("message") or "Approval required",
                    "reason": payload.get("reason") or payload.get("failure_code") or "",
                    "stage": payload.get("stage") or event.get("timestamp_stage") or event.get("node_id") or "",
                    "safety_class": payload.get("safety_class", "operator_review"),
                    "request_event_id": event.get("event_id", ""),
                    "requested_at": event.get("ts") or event.get("timestamp") or "",
                    "resolved_event_id": resolved_event.get("event_id", "") if resolved_event else "",
                    "resolved_at": resolved_event.get("ts", "") if resolved_event else "",
                    "decision": (resolved_event.get("payload", {}) if isinstance(resolved_event, dict) else {}).get("decision", "") if resolved_event else "",
                    "operator": (resolved_event.get("payload", {}) if isinstance(resolved_event, dict) else {}).get("operator", "") if resolved_event else "",
                    "payload": payload,
                }
            )
        pending = [item for item in approvals if item["status"] == "pending"]
        resolved_items = [item for item in approvals if item["status"] == "resolved"]
        return {"approvals": approvals, "pending": pending, "resolved": resolved_items}

    def _runtime_graph_handler_registry() -> HandlerRegistry:
        return review_catalog.review_handlers(services.controller._deps.agent_registry.names())

    return (
        _require_current_run,
        _attach_guardian_incident_note,
        _approval_events_for_run,
        _runtime_graph_handler_registry,
    )
