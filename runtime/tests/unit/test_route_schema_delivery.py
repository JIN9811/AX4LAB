"""Capture the inverse-route grammar at its real provider boundary without running a model."""
import json

import pytest

from agents.base_agent import primary_planning_backend
from agents.core.orchestrator.agent import OrchestratorAgent
from agents.core.orchestrator.experiment_route import inverse_route_response_schema
from backends.prompt_registry import PlanningPurpose
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
async def test_live_author_publishes_only_observed_topology_before_generation_finishes(planning_clients, monkeypatch):
    import httpx
    from app.inverse_route import _review_with_author
    ctx, _, _ = planning_clients
    observed = []
    inputs = {"source_policy": "operator_and_current_capabilities",
              "capabilities": {"equipment": {}, "analysis": {}},
              "roles": {"entry": "idle", "guard": "guardian", "success": "complete", "failure": "error"}}

    async def progress(phase, edits=None):
        if edits:
            observed.append((phase, edits))

    def chunk(content="", finish=None, **other):
        event = {"model": "gemma4:31b", "id": "draft1", "choices": [
            {"index": 0, "delta": {"content": content, **other}, "finish_reason": finish}]}
        return ("data: " + json.dumps(event) + "\n\n").encode()

    class Wire(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield chunk('{"kind":"plan","steps":[{"stage":"equip', reasoning_content="private")
            assert not observed
            yield chunk('ment","purpose":"private"}')
            assert observed == [("streaming_graph", [{"op":"add_node","stage":"equipment"}])]
            yield chunk(',{"stage":"analysis","purpose":"review"}],"graph_edit":{"title":"draft","outbound":{')
            assert len(observed[-1][1]) == 2
            yield chunk('"equipment":{"fallback":{"target":"analysis","reason":"private"},"cases":[]}')
            assert observed[-1][1][-1] == {"op":"connect","source":"equipment","target":"analysis"}
            assert "private" not in str(observed)
            yield chunk('}}}', "length")
            yield b'data: [DONE]\n\n'

    async def wire(self, request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, stream=Wire(), headers={"Content-Type":"text/event-stream"})

    monkeypatch.setattr(httpx.MockTransport, "handle_async_request", wire)
    with primary_planning_backend("vllm"), pytest.raises(ValueError, match="complete route response"):
        await _review_with_author(OrchestratorAgent().propose_experiment_route, None, ctx,
                                  "Measure SEA", inputs, None, None, 5, lambda: None, progress=progress)
    assert len(observed) == 3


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
