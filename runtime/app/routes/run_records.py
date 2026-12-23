"""Run records: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import mimetypes
from datetime import datetime, timezone
from typing import Annotated, Literal
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from utils.ids import make_event_id
from app.runtime_requests import RuntimeApprovalCreateRequest, RuntimeApprovalResolveRequest


def install_run_records(app: FastAPI, services):
    @app.get("/api/runs/{run_id}/approvals")
    async def get_runtime_approvals(run_id: str) -> dict[str, object]:
        """Return pending/resolved human approval items derived from runtime events."""
        if run_id != services._current_run_id() and not services._safe_run_dir(run_id).exists():
            raise HTTPException(status_code=404, detail=f"Unknown run_id={run_id}")
        queues = services._approval_events_for_run(run_id)
        return {"ok": True, "run_id": run_id, **queues}

    @app.post("/api/runs/{run_id}/approvals")
    async def request_runtime_approval(run_id: str, req: RuntimeApprovalCreateRequest) -> dict[str, object]:
        """Create a standard approval.requested event for the active run."""
        services._require_current_run(run_id)
        approval_id = make_event_id().replace("evt-", "approval-", 1)
        payload: dict[str, object] = {
            **req.payload,
            "approval_id": approval_id,
            "title": req.title,
            "reason": req.reason,
            "stage": req.stage or services.controller.snapshot().get("state", {}).get("stage", ""),
            "safety_class": req.safety_class,
            "requester": req.requester,
            "requires_human_approval": True,
            "status": "waiting_approval",
        }
        from orchestrator.approval_binding import reserve_operator_review
        records = services.controller._state.run_metadata.setdefault("runtime_approvals", {})
        if not reserve_operator_review(records, int(services.controller._deps.system_config.get("event_buffer_size", 300))):
            raise HTTPException(status_code=429, detail="Resolve a pending operator review before requesting another")
        records[approval_id] = {
            **payload, "source": "operator_request", "status": "pending",
            "requested_at": datetime.now(timezone.utc).isoformat(),
        }
        event = await services.controller.emit_runtime_event(
            event_type="approval.requested",
            message=req.title,
            payload=payload,
            level="WARNING",
            run_id=run_id,
        )
        queues = services._approval_events_for_run(run_id)
        return {"ok": True, "run_id": run_id, "approval_id": approval_id, "event": event, **queues}

    @app.post("/api/runs/{run_id}/approvals/{approval_id}/resolve")
    async def resolve_runtime_approval(run_id: str, approval_id: str, req: RuntimeApprovalResolveRequest) -> dict[str, object]:
        """Resolve one pending human approval request and broadcast approval.resolved."""
        services._require_current_run(run_id)
        queues = services._approval_events_for_run(run_id)
        pending_ids = {str(item.get("approval_id")) for item in queues["pending"]}
        if approval_id not in pending_ids:
            raise HTTPException(status_code=404, detail=f"Unknown pending approval_id={approval_id}")
        resolution_state = services.controller.apply_runtime_approval_resolution(
            approval_id=approval_id,
            decision=req.decision,
            operator=req.operator,
            note=req.note,
        )
        if not resolution_state["matched"]:
            raise HTTPException(status_code=409, detail=resolution_state.get("reason", "No matching pending approval"))
        payload = {
            "approval_id": approval_id,
            "decision": req.decision,
            "note": req.note,
            "operator": req.operator,
            "status": "resolved",
            "resolved_at": datetime.now(timezone.utc).isoformat(),
            "runtime_gate": resolution_state,
        }
        level = "INFO" if req.decision == "approved" else "WARNING"
        event = await services.controller.emit_runtime_event(
            event_type="approval.resolved",
            message=f"Approval {req.decision}: {approval_id}",
            payload=payload,
            level=level,
            run_id=run_id,
        )
        updated = services._approval_events_for_run(run_id)
        return {"ok": True, "run_id": run_id, "approval_id": approval_id, "event": event, **updated}

    async def _resolve_approval_compat(approval_id: str, decision: Literal["approved", "rejected", "cancelled"], req: RuntimeApprovalResolveRequest | None) -> dict[str, object]:
        """Resolve an approval through the package-level approval endpoint aliases."""
        run_id = services._current_run_id()
        if not run_id:
            raise HTTPException(status_code=404, detail="No active runtime run_id")
        payload = req or RuntimeApprovalResolveRequest(decision=decision)
        payload.decision = decision
        return await resolve_runtime_approval(run_id, approval_id, payload)

    @app.post("/api/approvals/{approval_id}/approve")
    async def approve_runtime_approval_compat(approval_id: str, req: RuntimeApprovalResolveRequest | None = None) -> dict[str, object]:
        """Compatibility endpoint for package-specified approval approval."""
        return await _resolve_approval_compat(approval_id, "approved", req)

    @app.post("/api/approvals/{approval_id}/reject")
    async def reject_runtime_approval_compat(approval_id: str, req: RuntimeApprovalResolveRequest | None = None) -> dict[str, object]:
        """Compatibility endpoint for package-specified approval rejection."""
        return await _resolve_approval_compat(approval_id, "rejected", req)

    @app.post("/api/approvals/{approval_id}/revise")
    async def revise_runtime_approval_compat(approval_id: str, req: RuntimeApprovalResolveRequest | None = None) -> dict[str, object]:
        """Compatibility endpoint for package-specified approval revision requests."""
        return await _resolve_approval_compat(approval_id, "cancelled", req)

    @app.get("/api/runs/{run_id}/events")
    async def get_runtime_run_events(
        run_id: str, limit: Annotated[int | None, Query(ge=1, le=10000)] = None,
    ) -> dict[str, object]:
        """Return the latest matching buffered events, not a durable replay cursor."""
        events = services.controller.recent_events(run_id=run_id, limit=limit)
        if not events and run_id != services._current_run_id() and not services._safe_run_dir(run_id).exists():
            raise HTTPException(status_code=404, detail=f"Unknown run_id={run_id}")
        return {"ok": True, "run_id": run_id, "events": events}

    @app.get("/api/runs/{run_id}/artifacts")
    async def get_runtime_run_artifacts(
        run_id: str, loop_index: int | None = None, agent: str | None = None,
        attempt_index: int | None = None,
    ) -> dict[str, object]:
        """List artifact files created under one run directory."""
        from utils.artifact_catalog import live_inventory
        if loop_index is not None and loop_index < 0:
            raise HTTPException(status_code=400, detail="loop_index must be zero or greater")
        if attempt_index is not None and attempt_index < 1:
            raise HTTPException(status_code=400, detail="attempt_index starts at one")
        return await asyncio.to_thread(live_inventory, services._artifact_run_dir(run_id), run_id,
                                       loop_index=loop_index, agent=agent, attempt_index=attempt_index)

    @app.get("/api/runs/{run_id}/artifact-file/{artifact_path:path}")
    async def get_runtime_run_artifact_file(run_id: str, artifact_path: str, download: bool = False) -> FileResponse:
        """Preview or download one artifact file under a run directory."""
        path = services._safe_run_artifact_path(run_id, artifact_path)
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return FileResponse(
            path,
            headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
            media_type=media_type,
            filename=path.name if download else None,
            content_disposition_type="attachment" if download else "inline",
        )

    @app.get("/api/artifacts")
    async def get_artifacts_compat(
        run_id: str | None = None, loop_index: int | None = None, agent: str | None = None,
        attempt_index: int | None = None,
    ) -> dict[str, object]:
        """Compatibility endpoint listing artifacts for a run or the active run."""
        selected_run_id = run_id or services._current_run_id()
        return await get_runtime_run_artifacts(selected_run_id, loop_index, agent, attempt_index)

    @app.get("/api/artifacts/{artifact_id:path}")
    async def get_artifact_compat(artifact_id: str, run_id: str | None = None, download: bool = False) -> FileResponse:
        """Compatibility endpoint serving one artifact by artifact_id."""
        decoded_run_id, artifact_path = services._parse_artifact_id(artifact_id, run_id=run_id)
        return await get_runtime_run_artifact_file(decoded_run_id, artifact_path, download=download)

    @app.post("/api/runtime/gpu-clear")
    async def runtime_gpu_clear() -> dict[str, object]:
        """Unload resident models and clear GPU memory pressure."""
        return await services.controller.clear_gpu()

    @app.get(
        "/api/docs/agent-baseline",
        tags=["documentation"],
        summary="Agent Integration Baseline",
        description="Returns the baseline markdown content used when integrating real programs into agents.",
    )
    async def get_agent_integration_baseline() -> dict[str, object]:
        """Return baseline doc content as JSON for API consumers."""
        content = services._load_agent_baseline_markdown()
        return {
            "name": "agent_program_baseline",
            "path": str(services.AGENT_BASELINE_DOC_PATH),
            "content": content,
        }

    @app.get(
        "/api/docs/agent-baseline.md",
        response_class=PlainTextResponse,
        tags=["documentation"],
        summary="Agent Integration Baseline (Raw Markdown)",
        description="Returns raw markdown text for the agent integration baseline document.",
    )
    async def get_agent_integration_baseline_markdown() -> PlainTextResponse:
        """Return baseline doc as raw markdown text."""
        return PlainTextResponse(services._load_agent_baseline_markdown(), media_type="text/markdown")
