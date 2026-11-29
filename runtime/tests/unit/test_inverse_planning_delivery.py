"""Inspect real, locally intercepted provider payloads for trusted inverse authoring."""
import json

import httpx
import pytest

from agents.base_agent import PlanningPurpose, primary_planning_backend
from app.inverse_authoring import blind_context
from agents.core.orchestrator.experiment_route import route_inference_packet
from backends.prompt_registry import get_system_prompt
from tests.unit.test_inverse_authoring_contract import Catalog, fixture
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,budget_field", [("vllm", "max_tokens"), ("openai", "max_completion_tokens")])
async def test_inverse_packet_survives_serialization_without_reference_topology(planning_clients, tmp_path, provider, budget_field):
    context, requests, _ = planning_clients
    inputs = blind_context(tmp_path, Catalog(), fixture(tmp_path), setup={})
    packet = route_inference_packet("시편 압축 최대 힘을 확인할 경로가 필요합니다.", inputs)
    prompt = json.dumps(packet, ensure_ascii=False)
    with primary_planning_backend(provider):
        answer = await context.complete("orchestrator_plan", prompt, planning_purpose=PlanningPurpose.INVERSE_ROUTE)
        await context.complete("orchestrator_plan", prompt)
    assert len(requests) == 2
    (destination, url, wire), (_, _, ordinary) = requests
    assert destination == provider
    assert url.endswith("/chat/completions")
    assert answer.raw["ax4lab_delivery"]["provider"] == provider
    assert wire["response_format"] == {"type": "json_object"}
    assert wire[budget_field] == 4096 and ordinary[budget_field] == 2048
    messages = wire["messages"]
    assert [m["role"] for m in messages] == [{"vllm":"system", "openai":"developer"}[provider], "user"]
    assert messages[1]["content"] == prompt and json.loads(messages[1]["content"]) == packet
    assert "propose connections" in messages[0]["content"].lower()
    assert "provided graph candidates" not in messages[0]["content"].lower()
    assert "LEAK_" not in json.dumps(messages)
    assert ordinary["messages"][0]["content"] == get_system_prompt("orchestrator_plan")
    assert context.llm_lease.owners == ["agent:orchestrator_plan"] * 2
    assert all("tools" not in payload and "tool_choice" not in payload for payload in (wire, ordinary))


@pytest.mark.asyncio
@pytest.mark.parametrize("task,pin,purpose,reference", [
    ("ordinary", True, PlanningPurpose.INVERSE_ROUTE, None),
    ("orchestrator_plan", False, PlanningPurpose.INVERSE_ROUTE, None),
    ("orchestrator_plan", True, "inverse_route", None),
    ("orchestrator_plan", True, PlanningPurpose.INVERSE_ROUTE, lambda: None),
])
async def test_invalid_purpose_never_reaches_provider(planning_clients, task, pin, purpose, reference):
    from contextlib import nullcontext
    context, requests, _ = planning_clients
    with (primary_planning_backend("vllm") if pin else nullcontext()), pytest.raises(ValueError):
        await context.complete(task, "An operator can type inverse_route", planning_purpose=purpose, reference_check=reference)
    assert not requests


@pytest.mark.asyncio
async def test_inverse_transport_error_preserves_selected_destination(planning_clients):
    context, requests, replies = planning_clients
    replies["vllm"] = httpx.ConnectError("private-detail")
    with primary_planning_backend("vllm"), pytest.raises(RuntimeError, match=r"^Planning request to vllm failed \(ConnectError\)\.$"):
        await context.complete("orchestrator_plan", "An offline test", planning_purpose=PlanningPurpose.INVERSE_ROUTE)
    assert [p for p, _, _ in requests] == ["vllm"]
