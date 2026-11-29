"""Exercise production planning adapters with an in-memory HTTP transport."""
import asyncio
from contextlib import asynccontextmanager
import json

import httpx
import pytest

from agents.base_agent import AgentContext, primary_planning_backend
from backends.model_router import ModelRouter
from backends.openai_client import OpenAIBackend
from backends.vllm_client import VLLMBackend


class RecordingLease:
    def __init__(self):
        self.owners = []

    @asynccontextmanager
    async def acquire(self, *, priority, owner, wait):
        self.owners.append(owner)
        yield


@pytest.fixture
def planning_clients(monkeypatch):
    for name in ("OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_REASONING_EFFORT", "OPENAI_TEMPERATURE"):
        monkeypatch.delenv(name, raising=False)
    endpoints = {"vllm": ("local-main", "gemma4:31b"), "openai": ("api-main", "gpt-fixture")}
    routers = {}
    adapters = {}
    requests = []
    replies = {}
    for provider, (endpoint, model) in endpoints.items():
        url = f"https://{provider}.invalid/v1"
        adapter = {"vllm": VLLMBackend, "openai": OpenAIBackend}[provider](base_url=url, api_key="fixture")
        adapter._endpoint_routes = {endpoint: {"base_url": url, "model": model}}
        adapters[provider] = adapter
        routers[provider] = ModelRouter({
            "task_routes": {"orchestrator_plan": "orchestrator", "ordinary": "orchestrator"},
            "models": {"orchestrator": {"primary": f"endpoint:{endpoint}"}},
        })
        replies[provider] = {
            "id": f"fixture-{provider}", "model": model + "-wire",
            "choices": [{"message": {"content": '{"kind":"plan"}'}}],
        }

    async def record(request):
        provider = request.url.host.split(".")[0]
        requests.append((provider, request.url.path, json.loads(request.content)))
        await asyncio.sleep(0)
        result = replies[provider]
        if isinstance(result, Exception):
            raise result
        return httpx.Response(200, json=result)

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(record), **kwargs))
    context = AgentContext(
        model_router=routers["vllm"], primary_backend=adapters["vllm"], fallback_backend=adapters["openai"],
        model_routers=routers, primary_backends=adapters, backend_fallbacks={"vllm": "openai"},
        rag=None, experiment_db=None, failure_memory=None, tools=None, llm_lease=RecordingLease(),
    )
    return context, requests, replies


@pytest.mark.asyncio
async def test_concurrent_planning_pins_primary_and_records_wire_identity(planning_clients):
    context, requests, _ = planning_clients

    async def plan(provider):
        with primary_planning_backend(provider):
            return await context.complete("orchestrator_plan", f"Answer JSON for {provider}.")

    gemma, api = await asyncio.gather(plan("vllm"), plan("openai"))
    assert context.active_backend == "vllm"
    assert context.llm_lease.owners == ["agent:orchestrator_plan"] * 2
    for response, provider, endpoint, model in [
        (gemma, "vllm", "local-main", "gemma4:31b"), (api, "openai", "api-main", "gpt-fixture")
    ]:
        assert response.model == f"endpoint:{endpoint}"
        assert response.raw["ax4lab_delivery"] == {
            "provider": provider, "endpoint": response.model,
            "model": model + "-wire", "response_id": f"fixture-{provider}",
        }
    assert len(requests) == 2
    for provider, path, payload in requests:
        assert path == "/v1/chat/completions"
        assert payload["model"] == {"openai": "gpt-fixture", "vllm": "gemma4:31b"}[provider]
        assert payload["response_format"] == {"type": "json_object"}
        assert payload[{"openai": "max_completion_tokens", "vllm": "max_tokens"}[provider]] == 2048
        assert payload["messages"][-1]["content"] == f"Answer JSON for {provider}."


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_receipt", [{"model": ""}, {"model": "bogus\nmodel"}, {"mock": True}, {"choices": []}])
async def test_unverified_reply_never_retries_another_provider(planning_clients, bad_receipt):
    context, requests, replies = planning_clients
    replies["vllm"].update(bad_receipt)
    with pytest.raises(RuntimeError), primary_planning_backend("vllm"):
        await context.complete("orchestrator_plan", "Only local delivery.")
    assert [provider for provider, _, _ in requests] == ["vllm"]
    # The legacy route still honors this installation's API-first fallback policy.
    with primary_planning_backend("vllm"):
        ordinary = await context.complete("ordinary", "Legacy task.")
    assert ordinary.raw["model"] == "gpt-fixture-wire"
    assert "ax4lab_delivery" not in ordinary.raw
    unscoped = await context.complete("orchestrator_plan", "Legacy planning.")
    assert unscoped.raw["model"] == "gpt-fixture-wire"
    assert [provider for provider, _, _ in requests] == ["vllm", "openai", "openai"]


@pytest.mark.asyncio
async def test_transport_failure_does_not_retry_or_disclose_provider_error(planning_clients):
    context, requests, replies = planning_clients
    replies["vllm"] = httpx.ConnectError("synthetic private transport detail")
    with primary_planning_backend("vllm"), pytest.raises(RuntimeError) as error:
        await context.complete("orchestrator_plan", "Only local delivery.")
    assert str(error.value) == "Planning request to vllm failed (ConnectError)."
    assert [item[0] for item in requests] == ["vllm"]


@pytest.mark.asyncio
async def test_missing_primary_configuration_fails_before_transport(planning_clients):
    context, requests, _unused_replies = planning_clients
    context.primary_backends.pop("openai")
    with pytest.raises(RuntimeError), primary_planning_backend("openai"):
        await context.complete("orchestrator_plan", "Only API delivery.")
    with pytest.raises(ValueError), primary_planning_backend("unknown"):
        pytest.fail("Unsupported destination accepted")
    assert not requests
