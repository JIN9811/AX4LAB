"""Design-owned adapters for the shared executable graph.

Each operation delegates to the existing Design preparation, decision, report and
handoff functions.  The graph changes routing only; it does not replace their
scientific or validation logic.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
from typing import Any, Mapping

from agents.base_agent import AgentResult
from agents.design.decision import decide_design
from agents.design.structure import design_implementation_structure
from agents.harness.integration import EndpointBindingChanged, InitialEndpointUnavailable, run_module_decision
from agents.harness.tasks import TaskScope
from agents.execution_graph import (
    ExecutionCatalog,
    ExecutionGraphError,
    ExecutionOperation,
    ExecutionRunResult,
    OperationResult,
    compile_execution_graph,
    current_execution_identity,
    installed_execution_graph,
    run_execution_graph,
)
from orchestrator.state import Mode


def default_design_execution_graph() -> dict[str, Any]:
    """Return the installed Design definition used when no module context exists."""
    return installed_execution_graph("design")


def _owner_input_revision(state):
    """Bind live Design-owned inputs, independently of the model-visible snapshot."""
    metadata_keys = ("orchestrator_design_contract", "bo_recommended_constraints", "bo_agent",
                     "next_design_request", "knowledge", "design_decision_settings")
    values = [state.run_id, state.experiment_id, state.loop_count, state.mode, state.active_goal,
              state.current_experiment_spec, {k: state.run_metadata.get(k) for k in metadata_keys}]
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _verify_revision(state, expected):
    if _owner_input_revision(state) != expected:
        raise ValueError("Design inputs changed after preparation")


def _verify_prepared(state, prepared):
    if "_owner_input_revision" in prepared:
        _verify_revision(state, prepared["_owner_input_revision"])


class BoundDesignHandoff(dict):
    """In-process owner evidence, never a field in the JSON handoff or archive."""
    __slots__ = ("_expected",)

    def __init__(self, data, expected):
        super().__init__(data)
        self._expected = expected

    def verify(self, state):
        _verify_revision(state, self._expected)


async def _harness_decision(agent, state, ctx, prepared):
    """Hand off only ordered JSON inputs. State, finalization and device authority stay with the owner."""
    def snapshot():
        fields = ("design_decision_settings", "orchestrator_design_contract", "bo_recommended_constraints")
        state_inputs = dict(run_id=state.run_id, loop_count=state.loop_count, active_goal=state.active_goal,
                            run_metadata={k: state.run_metadata[k] for k in fields if k in state.run_metadata})
        # Preserve the owner's presentation order across the coordinator's canonical JSON boundary.
        return json.dumps([state_inputs, {k: v for k, v in prepared.items() if k != "_owner_input_revision"}],
                          ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    identity = current_execution_identity()
    if not identity or (state.run_id, state.loop_count) != (identity["run_id"], identity["loop_index"]):
        raise ValueError("Design decision has no matching graph cycle")
    ordered = snapshot()
    expected = prepared["_owner_input_revision"]
    revision = hashlib.sha256((expected + ordered).encode()).hexdigest()
    scope = TaskScope(**identity, input_revision=revision)
    allowed = tuple(ctx.harness_settings.allowed_tools)
    protocol = ctx.harness_settings.tool_protocol
    evidence = {}

    async def decide(task):
        state_inputs, candidates = json.loads(task.payload["ordered_inputs"])
        result = await decide_design(agent, SimpleNamespace(**state_inputs), ctx, candidates,
                                     allowed_tools=allowed, tool_protocol=protocol)
        # Retain the owner's evidence on reconciliation failure, never the selection/handoff.
        evidence.update({k: result[k] for k in ("llm_used", "model", "trace", "knowledge_delivery") if k in result})
        return result

    try:
        decision = await run_module_decision(ctx, scope=scope, payload={"ordered_inputs": ordered}, worker=decide,
                                             verify_inputs=lambda: _verify_revision(state, expected))
    except (InitialEndpointUnavailable, EndpointBindingChanged) as exc:
        decision = {"schema": "design_decision.v1", "status": "failed", "llm_used": False, "trace": [],
                    **evidence, "run_id": scope.run_id, "loop_number": scope.loop_index + 1,
                    "failure_code": "DESIGN_DECISION_INVALID", "error_type": type(exc).__name__}
        if isinstance(exc, EndpointBindingChanged):
            decision["harness_task"] = exc.receipt
    _verify_prepared(state, prepared)
    if snapshot() != ordered:
        raise ValueError("Design inputs changed before result acceptance")
    return decision


def _reference_size(state):
    """Bind a nominal design to the supplied part's reviewed external dimensions."""
    from math import isfinite
    contract = state.run_metadata.get("orchestrator_design_contract") or {}
    spec = state.current_experiment_spec
    size = spec.get("specimen_size_mm")
    if (state.mode != Mode.LIVE or contract.get("phase") != "existing_specimen"
            or contract.get("run_id") != state.run_id or contract.get("status") != "ready"
            or contract.get("cycle_index") != 1 or contract.get("total_cycles") != 1
            or size != contract.get("specimen_size_mm") or size != spec["constraints"].get("specimen_size_mm")
            or not isinstance(size, list) or len(size) != 3
            or not all(type(n) in (float, int) and isfinite(n) and n > 0 for n in size)):
        raise ValueError("Invalid supplied specimen or mismatched Design intake")
    return size


def design_execution_catalog(agent: Any) -> ExecutionCatalog:
    """Bind public operation IDs to the existing Design owner's methods."""

    async def prepare(state, ctx, scope, config):
        supplied = ((state.current_experiment_spec or {}).get("constraints") or {}).get("existing_specimen") is True
        if supplied:
            _reference_size(state)
        enabled = (getattr(getattr(ctx, "harness_settings", None), "enabled", False)
                   and (state.mode != Mode.TEST or ctx.force_real_llm_in_test))
        revision = _owner_input_revision(state) if enabled or supplied else None
        prepared = agent._prepare_design_payload(state, ctx)
        from knowledge.experiment_history import design_history, has_history
        if has_history(ctx):
            history = await asyncio.to_thread(design_history, agent, state, ctx, prepared)
            if history:
                prepared["experiment_history"] = history
        if revision is not None:
            prepared["_owner_input_revision"] = revision
            _verify_prepared(state, prepared)
        return OperationResult("next", {"prepared": prepared})

    async def decide(state, ctx, scope, config):
        prepared = scope["prepared"]
        _verify_prepared(state, prepared)
        use_llm = state.mode != Mode.TEST or ctx.force_real_llm_in_test
        if not use_llm:
            decision = {"status": "deterministic_test", "trace": [], "llm_used": False}
            return OperationResult("accepted", {
                "decision": decision,
                "candidate": prepared["ranked"][0],
                "rationale": "Deterministic test-mode specimen candidate generated from docs algorithm.",
                "accepted_decision": True,
            })
        if getattr(getattr(ctx, "harness_settings", None), "enabled", False):
            decision = await _harness_decision(agent, state, ctx, prepared)
        else:
            decision = await decide_design(agent, state, ctx, prepared)
        if decision["status"] != "accepted":
            return OperationResult("blocked", {
                "decision": decision,
                "rationale": decision.get("reason", ""),
                "review_decision": True,
            })
        candidate = next(item for item in prepared["ranked"] if item["candidate_id"] == decision["candidate_id"])
        return OperationResult("accepted", {
            "decision": decision,
            "candidate": candidate,
            "rationale": decision["reason"],
            "accepted_decision": True,
        })

    async def finalize(state, ctx, scope, config):
        _verify_prepared(state, scope["prepared"])
        decision = scope["decision"]
        if decision.get("status") not in {"accepted", "deterministic_test"} or scope.get("accepted_decision") is not True:
            raise ExecutionGraphError("Design finalization requires an accepted decision")
        owner_decision = decision if decision.get("status") == "accepted" else None
        from utils.compute_pool import compute_enabled
        from workspaces.design.campaign import selected_campaign
        supplied = ((state.current_experiment_spec or {}).get("constraints") or {}).get("existing_specimen") is True
        if supplied:
            from agents.design.geometry_adapter import finalize_reference
            payload = finalize_reference(agent, state, ctx, scope["prepared"], scope["candidate"],
                                         owner_decision, _reference_size(state))
        elif compute_enabled() or selected_campaign(state, scope["candidate"], ctx):
            payload = await agent._finalize_design_payload_async(state, ctx, scope['prepared'], scope['candidate'], owner_decision)
        else:
            payload = agent._finalize_design_payload(state, ctx, scope["prepared"], scope["candidate"], owner_decision)
        _verify_prepared(state, scope["prepared"])
        if owner_decision is None:
            payload["design_decision"] = decision
        if scope["prepared"].get("experiment_history"):
            for key in ("design_report", "design_agent_report"):
                if key in payload:
                    payload[key]["experiment_history"] = scope["prepared"]["experiment_history"]
        data = {**payload, "rationale": scope["rationale"]}
        if "_owner_input_revision" in scope["prepared"]:
            data = BoundDesignHandoff(data, scope["prepared"]["_owner_input_revision"])
        result = AgentResult(
            success=True,
            summary="Specimen experiment design selected",
            data=data,
        )
        return OperationResult("next", {"agent_result": result})

    async def review_result(state, ctx, scope, config):
        decision = scope["decision"]
        if scope.get("review_decision") is not True:
            raise ExecutionGraphError("Design review result requires a blocked decision")
        blocked_report = {
            "schema": "design_report.v1", "run_id": state.run_id,
            "report_id": f"design-report-{state.run_id or 'run'}-{state.loop_count + 1}",
            "loop_index": state.loop_count + 1, "status": decision["status"],
            "evaluation_semantics": "evidence_based_v1", "design_decision": decision,
            "handoff_to_specimen": {"required_fields_present": False, "status": "blocked"},
            "next_action": "review_design_decision", "candidate_evaluation": {},
        }
        result = AgentResult(
            success=False,
            summary="Design decision requires owner review",
            data={
                "design_decision": decision,
                "failure_code": decision.get("failure_code"),
                "design_report": blocked_report,
                "design_agent_report": {**blocked_report, "schema": "design_agent_report.v1"},
            },
            next_hint="Review Design decision evidence; no candidate was committed.",
        )
        return OperationResult("next", {"agent_result": result})

    return ExecutionCatalog(
        module_id="design",
        operations=(
            ExecutionOperation(
                "design.prepare", prepare, label="Prepare candidates and evidence",
                produces=("prepared",),
            ),
            ExecutionOperation(
                "design.decide", decide, label="Composite bounded suitability decision",
                requires=("prepared",), produces=("decision", "rationale"),
                outcomes=("accepted", "blocked"), llm=True,
                outcome_produces={
                    "accepted": ("candidate", "accepted_decision"),
                    "blocked": ("review_decision",),
                },
            ),
            ExecutionOperation(
                "design.finalize", finalize, label="Finalize accepted design and handoff",
                requires=("prepared", "decision", "candidate", "rationale", "accepted_decision"),
                produces=("agent_result",),
            ),
            ExecutionOperation(
                "design.review_result", review_result, label="Return review-required result",
                requires=("decision", "review_decision"), produces=("agent_result",),
            ),
        ),
        required_outputs=("agent_result",),
        implementation_structure=design_implementation_structure,
    )


async def execute_design_graph(
    agent: Any,
    state: Any,
    ctx: Any,
    *,
    graph: Mapping[str, Any] | None = None,
    emit: Any = None,
    invocation: Mapping[str, Any] | None = None,
) -> ExecutionRunResult:
    """Compile one detached Design definition and execute its registered route."""
    compiled = compile_execution_graph(
        deepcopy(dict(graph)) if graph is not None else default_design_execution_graph(),
        design_execution_catalog(agent),
    )
    execution = await run_execution_graph(compiled, state, ctx, emit=emit, invocation=invocation)
    if isinstance(execution.result, AgentResult) and isinstance(execution.result.data, BoundDesignHandoff):
        execution.result.data.verify(state)  # A graph-completion observer may have yielded.
    return execution
