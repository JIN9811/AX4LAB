"""Amendments use the registered text-only planner and a smaller output budget."""
import json

import pytest

from agents.base_agent import primary_planning_backend
from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema
from backends.prompt_registry import PlanningPurpose, get_system_prompt
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "vllm"])
async def test_amendment_is_bounded_and_keeps_the_existing_provider_boundary(planning_clients, provider):
    ctx, calls, _ = planning_clients
    purpose = PlanningPurpose.ROUTE_AMENDMENT
    grammar = InverseRouteResponseSchema({"type": "object", "properties": {}, "additionalProperties": False})
    with primary_planning_backend(provider):
        await ctx.complete("orchestrator_plan", json.dumps({"operation": "amend_experiment_graph"}),
                           owner="orchestrator_agent", planning_purpose=purpose, inverse_route_schema=grammar)
        with pytest.raises(ValueError):
            await ctx.complete("orchestrator_plan", "x", owner="knowledge_agent",
                               planning_purpose=purpose, inverse_route_schema=grammar)
        with pytest.raises(ValueError):
            await ctx.complete("orchestrator_plan", "x", owner="orchestrator_agent", planning_purpose=purpose)

    assert [call[0] for call in calls] == [provider]
    body = calls[0][2]
    assert body.get("max_tokens", body.get("max_completion_tokens")) == 1024
    assert body["messages"][0]["content"] == get_system_prompt("orchestrator_plan", planning_purpose=purpose)
    if provider == "vllm":
        assert body["response_format"]["json_schema"]["schema"] == grammar.schema
    with pytest.raises(ValueError):
        await ctx.complete("orchestrator_plan", "x", owner="orchestrator_agent", planning_purpose=purpose,
                           inverse_route_schema=grammar)
