"""Explicit handoff to the existing ORC author. Nothing in this router admits a run."""
import json
from time import monotonic

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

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
    alternative_to: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_pending_id: str | None = Field(default=None, min_length=1, max_length=160)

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


class ReviewRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    session_id: str = Field(min_length=1, max_length=160)
    run_id: str = Field(min_length=1, max_length=160)
    pending_id: str = Field(min_length=1, max_length=160)
    review_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    def resolve(self, owner):
        from app.route_authoring import verify_draft
        pending = owner._planning_pending_request()
        draft = route_conversation.current(pending)
        if (not draft or pending["pending_id"] != self.pending_id or draft["digest"] != self.review_digest
                or self.session_id != owner._planning_session_id or self.session_id != owner._state.active_session_id
                or self.run_id != owner._state.run_id or draft["run_id"] != self.run_id
                or draft["session_id"] != self.session_id):
            raise HTTPException(409, "Reopen the current ORC review.")
        verify_draft(draft)
        return pending["request"], draft


def setup_comparison(owner, proposed):
    """Only unit-declared numeric values may leave the owner readback boundary."""
    from app.planning_setup import _numerical_offer
    catalog = owner._planning_setup_catalog()
    rows = []
    for row in catalog.describe(owner._state, None):
        fields = (row.get("setup") or {}).get("fields", [])
        selected = [field for field in fields if field["field"] in proposed]
        if not selected:
            continue
        current = catalog.readback(row["owner"], owner._state) or {}
        for field in selected:
            key = field["field"]
            actual, value = current.get(key), proposed[key]
            offer = _numerical_offer(field, value, actual)
            if not offer:
                continue
            _, units = offer
            if isinstance(units, dict):
                actual = {k:actual[k] for k in value}
            elif type(actual) not in (int, float):
                actual = None
            rows.append({"field":key, "owner":row["owner"], "units":units, "proposed":value,
                         "observed":actual, "status":"unknown" if actual is None else
                         "match" if value == actual else "different"})
    return rows


def review_summary(owner, ref):
    from app import inverse_route
    from app.planning_dialogue import dialogue_for
    from app.reviewed_run import ReviewedPlanRequest, reviewed_route
    from app.route_authoring import inventory, environment_digest
    from orchestrator.approval_binding import fingerprint

    request, draft = ref.resolve(owner)
    record = draft.get("inverse_design") or {}
    protocol = record.get("proposed_protocol") or {}
    brief = draft.get("planning_brief") or {}
    holds = []
    result = dict(review_digest=draft["digest"], revision=draft["revision"],
                  provider=(draft.get("delivery") or {}).get("provider"),
                  author_ms=draft.get("author_ms"), stage_path=[s["stage"] for s in draft["stages"]],
                  package_digest=record.get("inputs_digest"),
                  task_digest=fingerprint(brief.get("initial_request", "")),
                  clarifications=len(brief.get("clarifications", [])),
                  reviewed=request.get("reviewed_digest") == draft["digest"],
                  execution_enabled=False, graph_compiled=bool(draft.get("authored_graph")),
                  installed_match=False, holds=holds, capabilities={}, setup=[],
                  metrics=[{"metric":e["metric"], "unit":e["unit"]} for e in protocol.get("endpoints", [])])
    if draft["kind"] == "clarify" or request.get("edit_question"):
        holds.append("clarification")
    if draft["kind"] == "unmatched":
        holds.append("invalid_graph")
    if draft.get("protocol_holds") or draft.get("objective_holds"):
        holds.append("science")
    if not inverse_route.independent_review(draft):
        holds.append("legacy_contract")
        return result
    if draft["setup_revision"] != owner._setup_store().revision():
        holds.append("setup_changed")
        return result
    context = inventory(owner, include_studies=False)[1]
    if (draft["environment"] != environment_digest(context)
            or record["activation_digest"] != inverse_route.activation_digest(owner, draft["owner_names"])):
        holds.append("evidence_changed")
        return result
    try:
        inputs = inverse_route.verify_scope(owner, draft, context, dialogue_for(owner).values())
    except ValueError:
        holds.append("capabilities_changed")
        return result
    owners = {name:row["owner"] for graph in context["graphs"] for name,row in graph["stages"].items()}
    result["capabilities"] = {stage:{"owner":owners.get(stage), "availability":cap.get("availability", {}),
        **{k:cap.get(k, []) for k in ("operations", "inputs", "outputs", "evidence_inputs", "evidence_outputs")}}
        for stage, cap in inputs["capabilities"].items()}
    equipment = inputs["equipment"]
    result["connections"] = sum(d["connection"] == "connected" for d in equipment["devices"])
    result["registered_skills"] = len(equipment["skill_catalog"]["skills"])
    result["setup"] = setup_comparison(owner, inputs.get("setup", {}))
    result["operations"] = [{"stage":step["stage"], "operation":step["operation"]}
                            for step in record.get("proposed_itinerary", []) if step.get("operation")]
    if result["operations"]:
        holds.append("operation_unbound")
    if not holds:
        try:
            _, _, native, _, _ = reviewed_route(owner, ReviewedPlanRequest(
                session_id=ref.session_id, review_digest=ref.review_digest), draft_only=True)
            result.update(installed_match=True, graph_digest=native["graph_digest"])
        except ValueError:
            holds.append("installed_graph")
    return result


def register(router, get_controller):
    @router.post("/api/planning/route-design/validate")
    async def validate(body: ReviewRef):
        from orchestrator.experimental_setup import SetupValidationError
        owner = get_controller()
        idle(owner)
        async with owner._planning_request_lock:
            started = monotonic()
            try:
                report = review_summary(owner, body)
                body.resolve(owner)
            except (ValueError, KeyError, TypeError, OSError, SetupValidationError) as exc:
                raise HTTPException(409, "Could not verify the current review. Reopen ORC.") from exc
            return {**report, "validation_ms":round((monotonic() - started) * 1000)}

    @router.post("/api/planning/route-design/brief")
    async def brief(request: Request, body: BriefRequest):
        owner = get_controller()
        text = body.author_text()
        idle(owner)
        async with owner._planning_request_lock:
            info = check(owner, request, body, system=False)
            scope = owner._planning_intake_scope()
            pending = scope["pending"]
            intent = "infer_experiment_route"
            if pending or body.alternative_to or body.expected_pending_id:
                parent = route_conversation.current(pending)
                if (not parent or parent.get("kind") != "plan" or pending["request"].get("edit_question")
                        or parent["digest"] != body.alternative_to or pending["pending_id"] != body.expected_pending_id):
                    raise HTTPException(409, "Finish the current ORC review or explicitly select it for an alternative.")
                intent = "new_route_draft"
            if (scope["setup_revision"] != body.setup_revision
                    or not planning_recovery._idle_for_research(owner)
                    or owner._state.active_session_id != body.session_id):
                raise HTTPException(409, "Review the current ORC conversation and Setup before creating a draft.")
            started = monotonic()
            with (conversation(owner), lease(owner), live_destination(owner, body.route_revision),
                  primary_planning_backend(info["provider"])):
                result = await route_conversation.turn(owner, text, intent, scope)
            check(owner, request, body, system=False)
            return {**result, "author_ms": round((monotonic() - started) * 1000)}
