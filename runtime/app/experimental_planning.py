"""Explicit handoff to the existing ORC author. Nothing in this router admits a run."""
import json
from time import monotonic

from fastapi import HTTPException, Request
from pydantic import Field

from agents.base_agent import primary_planning_backend
from app import planning_recovery, route_conversation
from app.chat_attachment_routes import live_destination
from app.live_conversation import Scope, check, idle
from app.session_context import lease
from app.session_context_window import conversation
from knowledge.credential_guard import admit_credential_free_text


class BriefRequest(Scope):
    setup_revision: int = Field(ge=0)
    goal: str = Field(min_length=1, max_length=2000)
    conditions: str = Field(default="", max_length=1200)
    references: str = Field(default="", max_length=600)
    unknowns: str = Field(default="", max_length=600)
    confirmed: bool

    def author_text(self):
        if not self.confirmed or not self.goal.strip():
            raise HTTPException(422, "Confirm the research question before submitting.")
        parts = [("Goal", self.goal), ("Conditions", self.conditions),
                 ("References (unverified)", self.references), ("Open questions", self.unknowns)]
        text = "\n".join(f"{key}: {value.strip()}" for key, value in parts if value.strip())
        try:
            admit_credential_free_text(text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if len(json.dumps(text, ensure_ascii=False).encode()) > 8000:
            raise HTTPException(422, "Shorten the brief to leave room for clarification.")
        return text


def register(router, get_controller):
    @router.post("/api/planning/route-design/brief")
    async def brief(request: Request, body: BriefRequest):
        owner = get_controller()
        text = body.author_text()
        idle(owner)
        async with owner._planning_request_lock:
            info = check(owner, request, body, system=False)
            scope = owner._planning_intake_scope()
            if (scope["pending"] or scope["setup_revision"] != body.setup_revision
                    or not planning_recovery._idle_for_research(owner)
                    or owner._state.active_session_id != body.session_id):
                raise HTTPException(409, "Review the current ORC conversation and Setup before creating a draft.")
            started = monotonic()
            with (conversation(owner), lease(owner), live_destination(owner, body.route_revision),
                  primary_planning_backend(info["provider"])):
                result = await route_conversation.turn(owner, text, "infer_experiment_route", scope)
            check(owner, request, body, system=False)
            return {**result, "author_ms": round((monotonic() - started) * 1000)}
