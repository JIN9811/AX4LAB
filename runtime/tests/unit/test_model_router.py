"""
Unit tests for model router task selection.
"""

from backends.model_router import ModelRouter
from backends.llm_lease import LLMLeaseCoordinator
from utils.config_loader import load_yaml
from utils.runtime_paths import resolve_runtime_path


def test_model_router_selects_task_role() -> None:
    cfg = {
        "models": {"orchestrator": {"primary": "a", "fallback": "b"}},
        "task_routes": {"orchestrator_plan": "orchestrator"},
    }
    router = ModelRouter(cfg)
    selection = router.select("orchestrator_plan")
    assert selection.role == "orchestrator"
    assert selection.primary == "a"
    assert selection.fallback == "b"


def test_vllm_orchestrator_selects_registered_local_endpoint() -> None:
    cfg = load_yaml(resolve_runtime_path("configs/models.yaml"))
    vllm_cfg = dict(cfg)
    vllm_cfg["models"] = dict(cfg["backend_models"]["vllm"])
    router = ModelRouter(vllm_cfg)

    selection = router.select("orchestrator_plan")

    assert selection.primary == "endpoint:local-main"
    assert selection.fallback is None
    endpoints = load_yaml(resolve_runtime_path("configs/system.yaml"))["llm_connections"]["endpoints"]
    record = endpoints[selection.primary.removeprefix("endpoint:")]
    assert record["provider"] == "vllm" and record["model"]
    assert record["management_id"] == "local-main"


def test_backend_fallback_defaults_to_openai() -> None:
    cfg = load_yaml(resolve_runtime_path("configs/models.yaml"))

    assert cfg["backend"]["default"] == "vllm"
    assert cfg["backend"]["fallback"] == "openai"
    assert cfg["backend_models"]["openai"]["orchestrator"]["primary"] == "endpoint:api-main"
    endpoints = load_yaml(resolve_runtime_path("configs/system.yaml"))["llm_connections"]["endpoints"]
    assert endpoints["api-main"]["provider"] == "openai" and endpoints["api-main"]["model"]

import pytest
import asyncio

from agents.base_agent import AgentContext
from backends.llm_backend import BaseLLMBackend, LLMResponse
from knowledge.experiment_db import ExperimentDB
from knowledge.failure_memory import FailureMemory
from knowledge.rag import HybridRAG
from mcp_tools.tool_registry import ToolRegistry


class _OrderBackend(BaseLLMBackend):
    def __init__(self, name: str, calls: list[tuple[str, str]], *, fail: bool = False) -> None:
        self.name = name
        self.calls = calls
        self.fail = fail

    async def complete(self, *, model: str, system_prompt: str, user_prompt: str, metadata=None) -> LLMResponse:
        self.calls.append((self.name, model))
        if self.fail:
            raise RuntimeError(f"{self.name} failed")
        return LLMResponse(text=f"ok:{self.name}:{model}", model=model, raw={})


@pytest.mark.asyncio
@pytest.mark.parametrize('task,expected', [('equipment_workflow_decision', 'json_object'), ('guardian_reasoning', None)])
async def test_equipment_request_requires_json_on_backend_boundary(task, expected):
    class MetadataBackend(_OrderBackend):
        async def complete(self, **kwargs):
            return LLMResponse(text='{}', model=kwargs['model'], raw={'metadata': kwargs['metadata']})
    backend = MetadataBackend('fixture', [])
    router = ModelRouter({'models': {'owner': {'primary': 'fixture'}}, 'task_routes': {task: 'owner'}})
    ctx = AgentContext(model_router=router, primary_backend=backend, fallback_backend=backend,
        rag=HybridRAG(local_index=None, web_retriever=None), experiment_db=ExperimentDB(),
        failure_memory=FailureMemory(), tools=ToolRegistry())
    response = await ctx.complete(task, 'Return JSON')
    assert response.raw['metadata'].get('response_format') == expected


class _ModelBehaviorBackend(BaseLLMBackend):
    def __init__(self, name: str, calls: list[tuple[str, str]], behavior: dict[str, object]) -> None:
        self.name = name
        self.calls = calls
        self.behavior = behavior

    async def complete(self, *, model: str, system_prompt: str, user_prompt: str, metadata=None) -> LLMResponse:
        self.calls.append((self.name, model))
        value = self.behavior.get(model, f"ok:{self.name}:{model}")
        if isinstance(value, Exception):
            raise value
        return LLMResponse(text=str(value), model=model, raw={})


class _ManagedStatusBackend(_OrderBackend):
    def __init__(self, name: str, calls: list[tuple[str, str]], *, loaded: bool) -> None:
        super().__init__(name, calls)
        self.loaded = loaded
        self.status_calls = 0
        self.prepare_calls = 0

    async def managed_model_statuses(self):
        self.status_calls += 1
        return {"enabled": True, "models": [{"model": "local-primary", "loaded": self.loaded}]}

    async def prepare_model(self, model: str) -> None:
        self.prepare_calls += 1


@pytest.mark.asyncio
@pytest.mark.parametrize("ready", [True, False])
async def test_runtime_uses_serving_local_before_enabled_api(ready) -> None:
    calls: list[tuple[str, str]] = []
    vllm = _OrderBackend("vllm", calls, fail=False)
    vllm.is_serving = lambda reference: ready and reference == "local-primary"
    openai = _OrderBackend("openai", calls, fail=False)
    vllm_router = ModelRouter(
        {
            "models": {"orchestrator": {"primary": "local-primary", "fallback": "local-fallback"}},
            "task_routes": {"orchestrator_plan": "orchestrator"},
        }
    )
    openai_router = ModelRouter(
        {
            "models": {"orchestrator": {"primary": "api-primary"}},
            "task_routes": {"orchestrator_plan": "orchestrator"},
        }
    )
    ctx = AgentContext(
        model_router=vllm_router,
        primary_backend=vllm,
        fallback_backend=openai,
        rag=HybridRAG(local_index=None, web_retriever=None),
        experiment_db=ExperimentDB(),
        failure_memory=FailureMemory(),
        tools=ToolRegistry(),
        active_backend="vllm",
        model_routers={"vllm": vllm_router, "openai": openai_router},
        primary_backends={"vllm": vllm, "openai": openai},
        fallback_backends={"vllm": openai},
        backend_fallbacks={"vllm": "openai"},
    )

    response = await ctx.complete("orchestrator_plan", "hello")

    if ready:
        assert response.text == "ok:vllm:local-primary"
        assert calls == [("vllm", "local-primary")]
    else:
        assert response.text == "ok:openai:api-primary"
        assert calls == [("openai", "api-primary")]


@pytest.mark.asyncio
async def test_readiness_is_observed_per_role_and_expires(monkeypatch):
    import httpx
    from backends.vllm_client import VLLMBackend
    from backends.endpoint_routes import inference_routes
    local = VLLMBackend(base_url="http://127.0.0.1:8001/v1")
    api = _OrderBackend("openai", [])
    local._endpoint_routes = {
        name: dict(id=name, provider="vllm", model=name, base_url=local._base_url, capabilities={"text": True})
        for name in ("planner", "worker")
    }
    router = ModelRouter({"models": {"orchestrator": {"primary": "endpoint:planner"},
                                     "worker": {"primary": "endpoint:worker"}},
                          "task_routes": {"orchestrator_plan": "orchestrator"}})
    api_router = ModelRouter({"models": {"worker": {"primary": "cloud"}}})
    ctx = AgentContext(router, local, api, None, None, None, None,
        model_routers={"vllm": router, "openai": api_router},
        primary_backends={"vllm": local, "openai": api},
        fallback_backends={"vllm": api}, backend_fallbacks={"vllm": "openai"})
    requests = []
    async def get(self, url, **kwargs):
        requests.append(url)
        return httpx.Response(200, json={"data": [{"id": "worker"}]}, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    await local.refresh_serving(["endpoint:planner", "endpoint:worker"])
    assert requests and set(requests) == {"http://127.0.0.1:8001/v1/models"}
    assert inference_routes(ctx, "orchestrator_plan")[0][0] == "openai"
    assert inference_routes(ctx, "design_reasoning")[0][0] == "vllm"
    assert inference_routes(ctx, "orchestrator_plan", llm={"model": "endpoint:planner"})[0][0] == "vllm"
    assert inference_routes(ctx, "design_reasoning", active="openai")[0][0] == "openai"
    local._endpoint_routes["worker"]["model"] = "replacement"
    assert inference_routes(ctx, "design_reasoning")[0][0] == "openai"
    local._endpoint_routes["worker"]["model"] = "worker"
    monkeypatch.setattr("backends.vllm_client.monotonic", lambda: float("inf"))
    assert inference_routes(ctx, "design_reasoning")[0][0] == "openai"


@pytest.mark.asyncio
@pytest.mark.parametrize("flags", [{"status":"loading"}, {"ready":False}, {"ready":True}])
async def test_only_ready_local_registration_admitted_for_curation(monkeypatch, flags):
    import httpx
    from backends.vllm_client import VLLMBackend
    backend = VLLMBackend()
    backend._endpoint_routes = {"a": dict(id="a", provider="vllm", model="m", base_url=backend._base_url)}
    router = ModelRouter({"models":{"worker":{"primary":"endpoint:a"}}})
    ctx = AgentContext(router, backend, backend, None, None, None, None)
    async def get(self, url, **kwargs):
        return httpx.Response(200, json={"data":[{"id":"m", **flags}]}, request=httpx.Request("GET", url))
    async def deployments():
        return {"enabled":True, "models":[]}
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr(backend, "managed_model_statuses", deployments)
    await backend.refresh_serving(["endpoint:a"])
    assert backend.is_serving("endpoint:a") is (flags.get("ready") is True)
    assert await ctx.selected_model_loaded("knowledge_query") is (flags.get("ready") is True)


@pytest.mark.asyncio
async def test_empty_openai_api_fallback_response_continues_to_local_model_fallback() -> None:
    calls: list[tuple[str, str]] = []
    vllm = _ModelBehaviorBackend(
        "vllm",
        calls,
        {
            "local-primary": RuntimeError("local primary failed"),
            "local-fallback": "ok:vllm:local-fallback",
        },
    )
    openai = _ModelBehaviorBackend("openai", calls, {"api-primary": ""})
    vllm_router = ModelRouter(
        {
            "models": {"orchestrator": {"primary": "local-primary", "fallback": "local-fallback"}},
            "task_routes": {"orchestrator_plan": "orchestrator"},
        }
    )
    openai_router = ModelRouter(
        {
            "models": {"orchestrator": {"primary": "api-primary"}},
            "task_routes": {"orchestrator_plan": "orchestrator"},
        }
    )
    ctx = AgentContext(
        model_router=vllm_router,
        primary_backend=vllm,
        fallback_backend=openai,
        rag=HybridRAG(local_index=None, web_retriever=None),
        experiment_db=ExperimentDB(),
        failure_memory=FailureMemory(),
        tools=ToolRegistry(),
        active_backend="vllm",
        model_routers={"vllm": vllm_router, "openai": openai_router},
        primary_backends={"vllm": vllm, "openai": openai},
        fallback_backends={"vllm": openai},
        backend_fallbacks={"vllm": "openai"},
    )

    response = await ctx.complete("orchestrator_plan", "hello")

    assert response.text == "ok:vllm:local-fallback"
    assert calls == [("openai", "api-primary"), ("vllm", "local-primary"), ("vllm", "local-fallback")]


@pytest.mark.asyncio
async def test_agent_context_uses_shared_lease_without_changing_existing_complete_contract() -> None:
    calls: list[tuple[str, str]] = []
    backend = _OrderBackend("vllm", calls)
    router = ModelRouter(
        {
            "models": {"orchestrator": {"primary": "local-primary"}},
            "task_routes": {"orchestrator_plan": "orchestrator"},
        }
    )
    lease = LLMLeaseCoordinator()
    ctx = AgentContext(
        model_router=router,
        primary_backend=backend,
        fallback_backend=backend,
        rag=HybridRAG(local_index=None, web_retriever=None),
        experiment_db=ExperimentDB(),
        failure_memory=FailureMemory(),
        tools=ToolRegistry(),
        llm_lease=lease,
    )

    response = await ctx.complete("orchestrator_plan", "hello", priority=10, owner="workflow:test")

    assert response.text == "ok:vllm:local-primary"
    assert lease.status()["last_owner"] == "workflow:test"


@pytest.mark.asyncio
async def test_agent_and_module_calls_share_two_slots_and_keep_prompts_separate():
    from orchestrator.langgraph_runtime import ModuleRuntimeContext
    from orchestrator.state import Stage

    entered = {name: asyncio.Event() for name in ('agent', 'module', 'queued')}
    release = {name: asyncio.Event() for name in entered}
    models = []

    class ControlledBackend(BaseLLMBackend):
        async def complete(self, *, model, system_prompt, user_prompt, metadata=None):
            models.append(model)
            entered[user_prompt].set()
            await release[user_prompt].wait()
            return LLMResponse(text=user_prompt, model=model, raw={})

    backend = ControlledBackend()
    router = ModelRouter({'models': {'worker': {'primary': 'one-shared-model'}},
                         'task_routes': {'design_reasoning': 'worker'}})
    lease = LLMLeaseCoordinator()
    ctx = AgentContext(model_router=router, primary_backend=backend, fallback_backend=backend,
        rag=HybridRAG(local_index=None, web_retriever=None), experiment_db=ExperimentDB(),
        failure_memory=FailureMemory(), tools=ToolRegistry(), llm_lease=lease)
    module = ModuleRuntimeContext(ctx, {'id': 'design', 'llm': {'backend': 'vllm',
                                  'model': 'one-shared-model'}}, Stage.DESIGN)
    tasks = [asyncio.create_task(ctx.complete('design_reasoning', 'agent')),
             asyncio.create_task(module.complete('design_reasoning', 'module')),
             asyncio.create_task(ctx.complete('design_reasoning', 'queued'))]
    try:
        await asyncio.wait_for(asyncio.gather(entered['agent'].wait(), entered['module'].wait()), 1)
        assert not entered['queued'].is_set()
        assert lease.status()['active_count'] == 2
        release['module'].set()
        assert (await tasks[1]).text == 'module'
        await asyncio.wait_for(entered['queued'].wait(), 1)
        release['queued'].set()
        release['agent'].set()
        replies = await asyncio.wait_for(asyncio.gather(*tasks), 1)
        assert [reply.text for reply in replies] == ['agent', 'module', 'queued']
        assert models == ['one-shared-model'] * 3
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    assert not lease.status()['active']


@pytest.mark.asyncio
async def test_selected_model_loaded_does_not_prepare_or_load_model() -> None:
    calls: list[tuple[str, str]] = []
    backend = _ManagedStatusBackend("vllm", calls, loaded=False)
    router = ModelRouter(
        {
            "models": {"e4b": {"primary": "local-primary"}},
            "task_routes": {"knowledge_relation": "e4b"},
        }
    )
    ctx = AgentContext(
        model_router=router,
        primary_backend=backend,
        fallback_backend=backend,
        rag=HybridRAG(local_index=None, web_retriever=None),
        experiment_db=ExperimentDB(),
        failure_memory=FailureMemory(),
        tools=ToolRegistry(),
    )

    loaded = await ctx.selected_model_loaded("knowledge_relation")

    assert loaded is False
    assert backend.status_calls == 1
    assert backend.prepare_calls == 0
