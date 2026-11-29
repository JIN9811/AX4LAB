"""Capture the inverse-route grammar at its real provider boundary without running a model."""
import json

import pytest

from agents.base_agent import primary_planning_backend
from agents.core.orchestrator.agent import OrchestratorAgent
from agents.core.orchestrator.experiment_route import inverse_route_response_schema
from backends.prompt_registry import PlanningPurpose
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["vllm", "openai"])
async def test_owner_grammar_delivery_does_not_change_ordinary_calls(planning_clients, provider):
    ctx, calls, replies = planning_clients
    inputs = {"capabilities": {"weigh": {"operations": ["read_mass"]}},
              "roles": {"entry": "start", "guard": "review", "success": "done", "failure": "halt"}}
    marker = "never_use_this_as_a_schema"
    request = json.dumps({"response_schema": {"const": marker}})
    result = {"kind": "clarify", "language": "en", "steps": [], "summary": "Which mass units should be used?"}
    replies[provider]["choices"][0]["message"]["content"] = json.dumps(result)
    with primary_planning_backend(provider):
        proposal = await OrchestratorAgent().propose_experiment_route(ctx, request=request, inputs=inputs)
        await ctx.complete("orchestrator_plan", request, owner="orchestrator_agent")

    assert proposal.candidate.kind == "clarify"
    assert len(calls) == 2 and all(call[0] == provider for call in calls)
    author, ordinary = (call[2] for call in calls)
    packet = json.loads(author["messages"][-1]["content"])
    assert packet["response_schema"] == inverse_route_response_schema(inputs).schema
    assert marker not in json.dumps(packet["response_schema"])
    if provider == "vllm":
        assert author["response_format"] == {"type": "json_schema", "json_schema": {
            "name": "ax4lab_inverse_route", "strict": True, "schema": packet["response_schema"]}}
        assert "inverse_route_schema" not in author["metadata"]
    else:
        assert author["response_format"] == {"type": "json_object"}
    assert ordinary["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_raw_schema_and_wrong_owner_stop_before_transport(planning_clients):
    ctx, calls, _ = planning_clients
    typed = inverse_route_response_schema({})
    with primary_planning_backend("vllm"):
        for owner, schema, purpose in [
            ("orchestrator_agent", {"const": "from user"}, PlanningPurpose.INVERSE_ROUTE),
            ("knowledge_agent", typed, PlanningPurpose.INVERSE_ROUTE),
            ("orchestrator_agent", typed, None),
        ]:
            with pytest.raises(ValueError, match="schema"):
                await ctx.complete("orchestrator_plan", "question", owner=owner, planning_purpose=purpose,
                                   inverse_route_schema=schema)
    assert not calls
