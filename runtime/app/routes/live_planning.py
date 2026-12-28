"""Live planning: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from objectives.service import ObjectiveConflict
from app import session_context
from app.chat_attachment_routes import submit_attachment
from app import experiment_library
from app.runtime_requests import PlanningMessageRequest, PlanningBootstrapRequest


def install_live_planning(app: FastAPI, services):
    @app.get("/api/planning/workcell-timing")
    def get_workcell_timing():
        """Read the most recent accelerated comparison without contacting equipment."""
        from app.workcell_timing import latest_comparison
        return JSONResponse({"simulation": latest_comparison(services.controller._paths.memory_root)},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/planning/route-design/ide")
    async def get_authored_editor_draft(session_id: str = Query(min_length=1, max_length=160),
                                        route_review: str = Query(pattern=r"^(pending|[0-9a-f]{64})$")):
        """Return the current detached edit program and the reproducible native IDE document."""
        from app.route_editor import editor_view
        status, result = editor_view(services.controller, session_id, route_review)
        return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})

    @app.patch("/api/planning/session")
    async def change_live_evidence_context(req: session_context.EvidenceChange | session_context.ClearContext) -> dict:
        return JSONResponse(session_context.change(services.controller, req), headers={"Cache-Control": "no-store"})

    @app.get("/api/planning/messages")
    async def get_planning_messages(
        session_id: str | None = None,
        before: int | None = None,
        limit: int = 80,
    ) -> dict[str, object]:
        """Return one lazy-loaded page from the file-backed Live GUI transcript."""
        return services.controller.planning_messages_page(session_id=session_id, before=before, limit=limit)

    @app.post("/api/planning/bootstrap")
    async def post_planning_bootstrap(req: PlanningBootstrapRequest) -> dict[str, object]:
        """Start the Live GUI orchestrator model before the operator sends a message."""
        experiment_library.check_request(req.experiment)
        return await services.controller.bootstrap_live_orchestrator(
            goal=req.goal,
            backend=req.backend,
            constraints=dict(req.constraints),
            session_id=req.session_id,
        )

    @services.live_messages.post("/api/planning/message")
    async def post_planning_message(req: PlanningMessageRequest) -> dict[str, object]:
        """Ask the OrchestratorAgent model for live-planning guidance."""
        stop = req.message.strip().casefold() in {"stop", "정지", "emergency stop", "긴급정지", "긴급 정지"}
        if not stop:
            if req.experiment is not None and req.experiment.model_dump() != experiment_library.current():
                raise HTTPException(409, "Experiment changed. Reopen Live from Run Control.")
            if getattr(services.controller, "_experiment_selection", None) and req.session_id != services.controller._planning_session_id:
                raise HTTPException(409, "Planning session changed. Reload the selected experiment.")
        if "attachment" in req.model_fields_set:
            if req.campaign_review_action is not None:
                raise HTTPException(409, "Submit attachments separately from campaign decisions.")
            return await submit_attachment(services.controller, req)
        from orchestrator.experimental_setup import SetupConflict, SetupValidationError
        try:
            from contextlib import nullcontext
            from app.chat_attachment_routes import live_destination
            pinned = req.route_revision is not None and not stop
            with live_destination(services.controller, req.route_revision) if pinned else nullcontext():
                return await services.controller.planning_message(
                    message=req.message, goal=req.goal, backend=None if pinned else req.backend,
                    constraints=dict(req.constraints), session_id=req.session_id, setup_context=req.setup_context,
                    expected_pending_id=req.expected_pending_id,
                    **({"campaign_action": req.campaign_review_action} if req.campaign_review_action else {}))
        except ObjectiveConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail={"message": str(exc),
                "planning_session_id": services.controller._planning_session_id}) from exc
        except SetupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (SetupValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return get_planning_messages, post_planning_message
