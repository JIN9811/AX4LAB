"""
File purpose:
- Top-level orchestration reasoning agent for route planning and summary control.

Key classes/functions:
- OrchestratorAgent

Inputs/outputs:
- Input: current global state snapshot
- Output: high-level control summary

Dependencies:
- agents.base_agent.BaseAgent

Modification guide:
- Safe places to edit: prompt contents and summary fields
- Risky places to edit: returned keys consumed in run loop
- Related files: orchestrator/run_loop.py, backends/model_router.py
"""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from time import monotonic

from agents.base_agent import AgentContext, AgentResult, BaseAgent
from agents.core.orchestrator.behavior_contract import GroundingError, admit_interpretation, intent_request
from agents.core.orchestrator.experiment_route import (
    ExperimentRouteProposal, InferredRoute, InverseRouteResponseSchema, author_response_schema, read_route_reply, route_inference_packet,
)
from agents.core.orchestrator.operator_revision import OperatorRevision, operator_revision_request
from agents.core.orchestrator.source_repair import source_repair_schema
from agents.core.orchestrator.route_amendment import AmendmentResponse, amendment_request, apply_amendment
from agents.core.orchestrator.route_table import AuthoredPlanConflict
from backends.prompt_registry import PlanningPurpose
from orchestrator.approval_binding import fingerprint
from agents.execution_graph import execution_event_emitter, execution_graph_from_context
from agents.core.orchestrator.execution import default_orchestrator_execution_graph, execute_orchestrator_graph
from utils.agent_artifact_archive import archive_agent_run
from orchestrator.state import OrchestratorState
from orchestrator.supervisor import (
    build_decision_record,
    build_orchestrator_control_plane_snapshot,
    build_mission_contract,
    build_orchestration_plan,
    build_orchestrator_followup,
)


class OrchestratorAgent(BaseAgent):
    """Produces top-level reasoning text for current loop cycle."""

    name = "orchestrator_agent"

    async def review_failure(self, ctx, state, gate, **options):
        from .error_recovery import review
        return await review(ctx, state, gate, **options)

    def setup_descriptor(self) -> dict:
        return {"write_enabled": True, "fields": [
            {"id": "research.goal", "field": "active_goal", "type": "string", "required": True}]}

    def read_setup(self, state: OrchestratorState) -> dict:
        return {"active_goal": state.active_goal}

    def validate_setup(self, changes: dict, state: OrchestratorState) -> dict:
        if not isinstance(changes, dict) or set(changes) - {"active_goal"}:
            raise ValueError("Unsupported Orchestrator setup field")
        values = {**self.read_setup(state), **changes}
        goal = values["active_goal"]
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError("Research goal must be nonempty text")
        values["active_goal"] = goal.strip()
        return {"values": values, "warnings": [],
                "requires_confirmation": any(values[key] != value for key, value in changes.items())}

    def apply_setup(self, changes: dict, state: OrchestratorState, request_id: str) -> dict:
        if state.stage.value != "idle" or state.loop_count or state.experiment_evaluations:
            raise ValueError("Setup applies only to fresh-run inputs")
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("request_id is required")
        validated = self.validate_setup(changes, state)
        state.active_goal = validated["values"]["active_goal"]
        return {"owner": self.name, "request_id": request_id, "values": self.read_setup(state)}

    async def interpret_experiment_behavior(self, ctx, *, request, inputs, retained, timeout_s):
        packet, schema = intent_request(request, inputs, retained)
        from time import monotonic
        deadline = monotonic() + timeout_s if timeout_s is not None else None

        async def interpret(payload, remaining):
            return await ctx.complete("orchestrator_plan", json.dumps(payload, ensure_ascii=False),
                                      owner=self.name, priority=20, timeout_s=remaining,
                                      planning_purpose=PlanningPurpose.ROUTE_INTENT, inverse_route_schema=schema)
        reply = await interpret(packet, timeout_s)
        try:
            return admit_interpretation(reply, packet)
        except GroundingError as exc:
            if deadline is None or inputs.get("source_policy") != "operator_and_current_capabilities":
                raise
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise
            previous, delivery = read_route_reply(reply)
            repair = {**packet, "grounding_correction": {"previous": previous, "finding": str(exc),
                      "instruction": "Repair the cited examples using only operator language. Treat quantities "
                                     "as protocol. Use protocol_only when no specific control example is given, "
                                     "or ask the operator if a deciding requirement is missing."}}
            corrected = admit_interpretation(await interpret(repair, remaining), repair)
            if any(delivery[k] != corrected["delivery"][k] for k in ("endpoint", "provider", "model")):
                raise ValueError("The intent correction came from a different planning provider.")
            corrected["grounding_correction"] = {"original": fingerprint(previous), "finding": str(exc)}
            return corrected


    async def review_study_decisions(self, ctx, packet, timeout_s):
        sources = list(packet["review_findings"])
        owners = {s: {"type":"array", "maxItems":24, "items":{"type":"string","minLength":1,"maxLength":250}} for s in sources}
        schema = {"type":"object", "additionalProperties":False, "required":["outbound","rationale"], "properties":{
            "outbound":{"type":"object","properties":owners,"required":sources,"additionalProperties":False},
            "rationale":{"type":"string","minLength":1,"maxLength":240}}}
        if packet["operation"] == "review_study_precedence":
            fields = {}
            for source, finding in packet["review_findings"].items():
                port = {"enum":finding["current"]}
                move = {"type":"object","properties":{"move":port,"before":port},
                        "required":["move","before"],"additionalProperties":False}
                fields[source] = {"type":"array","minItems":1,"maxItems":24,"items":move}
            schema["properties"]["moves"] = {"type":"object","required":sources,"properties":fields,"additionalProperties":False}
            del schema["properties"]["outbound"]
            schema["required"] = ["moves","rationale"]
        reply = await ctx.complete("orchestrator_plan", json.dumps(packet, ensure_ascii=False), owner=self.name,
                                   priority=20, timeout_s=timeout_s, planning_purpose=PlanningPurpose.OPERATOR_REVISION,
                                   inverse_route_schema=InverseRouteResponseSchema(schema))
        document, receipt = read_route_reply(reply)
        return document, reply, receipt

    async def propose_experiment_route(
        self, ctx: AgentContext, *, request: str, inputs: dict,
        previous_operator_request: str | None = None, previous_design: dict | None = None,
        timeout_s: float | None = None,
    ) -> ExperimentRouteProposal:
        """Author one proposal from scoped capabilities before any execution graph is selected."""
        schema = author_response_schema(inputs)
        packet = route_inference_packet(request, inputs, previous_operator_request,
                                        previous_design=previous_design, response_format=schema)
        deadline = monotonic() + timeout_s if timeout_s is not None else None
        correction = None
        for attempt in range(2):
            remaining = deadline - monotonic() if deadline is not None else None
            if remaining is not None and remaining <= 0:
                raise TimeoutError("The scoped authoring budget expired.")
            packet_digest = fingerprint(packet)
            reply = await ctx.complete(
                "orchestrator_plan", json.dumps(packet, ensure_ascii=False),
                owner=self.name, priority=20, timeout_s=remaining, planning_purpose=PlanningPurpose.INVERSE_ROUTE,
                inverse_route_schema=schema,
            )
            # A complete, authenticated JSON reply is required before any corrective call.
            document, receipt = read_route_reply(reply)
            try:
                proposal = ExperimentRouteProposal.from_reply(packet_digest, reply, inputs=inputs,
                    author_scope_digest=fingerprint({"request": request, "inputs": inputs}))
            except ValueError as exc:
                if attempt or inputs.get("source_policy") != "operator_and_current_capabilities":
                    raise
                correction = {"provider_text_sha256": sha256(reply.text.encode()).hexdigest(),
                              "packet_digest": packet_digest, "delivery": receipt, "findings": [str(exc)[:1200]]}
                packet = {**packet, "rejected_proposal": {**correction, "response": document}}
                continue
            return replace(proposal, correction=correction)
        raise AssertionError("Unreachable bounded route authoring")

    async def revise_experiment_route(
        self, ctx: AgentContext, *, request: str, inputs: dict, previous: InferredRoute, parent_digest: str,
        findings: list[dict], timeout_s: float, answer_to: dict | None = None,
    ) -> OperatorRevision:
        """Author sparse changes to the exact review selected by the operator."""
        packet, schema = operator_revision_request(request, inputs, previous, parent_digest, findings, answer_to=answer_to)
        packet_digest = fingerprint(packet)
        reply = await self._operator_reply(ctx, packet, schema, timeout_s)
        return OperatorRevision.from_reply(packet, reply, previous=previous, inputs=inputs,
                                           parent_digest=parent_digest, expected_packet_digest=packet_digest, answer_to=answer_to)

    async def repair_experiment_route(self, ctx, *, original, rejected, previous, inputs, timeout_s):
        packet = rejected.correction_packet(original)
        packet_digest = fingerprint(packet)
        if packet["repair_format"] == "source_indexed.v2":
            from agents.core.orchestrator.indexed_repair import indexed_repair_schema
            schema = indexed_repair_schema(original)
        else:
            schema = source_repair_schema(original)
        if "itinerary_scope" in packet["repair"]:
            from agents.core.orchestrator.itinerary_lock import constrain_walk_schema
            schema = constrain_walk_schema(schema, packet["repair_format"], packet["repair"]["itinerary_scope"])
        reply = await self._operator_reply(ctx, packet, InverseRouteResponseSchema(schema), timeout_s)
        return OperatorRevision.from_correction(packet, reply, original=original, rejected=rejected, previous=previous,
                                               inputs=inputs, expected_packet_digest=packet_digest)

    async def replan_experiment_feedback(self, ctx, *, packet, timeout_s):
        from agents.core.orchestrator.feedback_replan import feedback_schema
        return await self._operator_reply(ctx, packet, InverseRouteResponseSchema(feedback_schema(packet)), timeout_s)

    async def resolve_feedback_decisions(self, ctx, *, packet, timeout_s):
        from agents.core.orchestrator.feedback_resolution import resolution_schema
        return await self._operator_reply(ctx, packet, InverseRouteResponseSchema(resolution_schema(packet)), timeout_s)

    async def answer_feedback_question(self, ctx, *, packet, validation_packet, timeout_s):
        from agents.core.orchestrator.feedback_resolution import clarification_schema
        return await self._operator_reply(ctx, packet, InverseRouteResponseSchema(clarification_schema(validation_packet)), timeout_s)

    async def repair_experiment_feedback(self, ctx, *, packet, timeout_s):
        from agents.core.orchestrator.feedback_segments import segment_schema
        return await self._operator_reply(ctx, packet, InverseRouteResponseSchema(segment_schema(packet)), timeout_s)

    async def complete_canvas_connections(self, ctx, *, packet, timeout_s):
        from agents.core.orchestrator.handoff_edits import handoff_schema
        return await self._operator_reply(ctx, packet, InverseRouteResponseSchema(handoff_schema(packet)), timeout_s)

    async def _operator_reply(self, ctx, packet, schema, timeout_s):
        return await ctx.complete(
            "orchestrator_plan", json.dumps(packet, ensure_ascii=False, separators=(",", ":")),
            owner=self.name, priority=20, timeout_s=timeout_s, planning_purpose=PlanningPurpose.OPERATOR_REVISION,
            inverse_route_schema=schema,
        )

    async def amend_experiment_route(
        self, ctx: AgentContext, *, request: str, inputs: dict, initial: ExperimentRouteProposal,
        findings: list[dict], timeout_s: float,
    ) -> AmendmentResponse:
        """Ask the same planning provider for a bounded revision of its own sealed response."""
        packet, schema = amendment_request(request, inputs, initial, findings)
        deadline = monotonic() + timeout_s
        correction = None
        for attempt in range(2):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("The scoped plan-correction budget expired.")
            reply = await ctx.complete(
                "orchestrator_plan", json.dumps(packet, ensure_ascii=False),
                owner=self.name, priority=20, timeout_s=remaining, planning_purpose=PlanningPurpose.ROUTE_AMENDMENT,
                inverse_route_schema=schema,
            )
            revision = AmendmentResponse.from_reply(packet, reply)
            if "itinerary_conflict" not in packet:
                return revision
            try:
                # Receipt and scope checks precede semantic validation. Unknown transport,
                # stale scope or foreign replies never enter this correction branch.
                apply_amendment(initial, inputs, revision)
            except AuthoredPlanConflict as exc:
                if attempt or "contract_repair" in packet:
                    raise
                correction = {"provider_text_sha256": revision.provider_text_sha256,
                              "packet_digest": revision.packet_digest, "delivery": revision.receipt,
                              "findings": exc.findings}
                packet = {**packet, "rejected_amendment": {**correction, "response": json.loads(reply.text)}}
                continue
            return replace(revision, correction=correction)
        raise AssertionError("Unreachable bounded plan correction")

    @archive_agent_run
    async def run(self, state: OrchestratorState, ctx: AgentContext, *,
                  context: dict | None = None, handlers: dict | None = None) -> AgentResult:
        execution = await execute_orchestrator_graph(
            self,
            state,
            ctx,
            context=context,
            handlers=handlers,
            graph=execution_graph_from_context(ctx, "orchestrator", default_orchestrator_execution_graph),
            emit=execution_event_emitter(ctx),
        )
        if not isinstance(execution.result, AgentResult):
            raise RuntimeError("Orchestrator execution graph completed without AgentResult")
        return execution.result
