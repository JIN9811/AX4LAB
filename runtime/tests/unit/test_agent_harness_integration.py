"""Offline adoption tests: real Design owner/graph/router, controlled endpoint I/O."""
import asyncio
import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agents.base_agent import AgentContext
from agents.design.agent import DesignAgent
from agents.design.execution import default_design_execution_graph
from agents.harness.context import ContextBudget, ContextBudgetExceeded, harness_request_budget
from agents.harness.journal import load_task_snapshots
from agents.harness.tasks import HarnessCoordinator
from backends.llm_lease import LLMLeaseCoordinator
from backends.model_router import ModelRouter
from graphs.schema import ModuleConfig
from orchestrator.langgraph_runtime import ModuleRuntimeContext
from orchestrator.state import Stage
from test_design_decision import request, state_for_test
from test_package_contracts import payload as package_payload, service as package_service


TOOLS = ["inspect_candidate", "inspect_history", "accept_candidate", "return_to_owner"]
NEW_SPEC = {"constraints": {"max_specimen_size_mm": [1, 1, 1]}}
ENABLED = {"enabled": True, "context_window_tokens": 100000, "allowed_tools": TOOLS}
MODULE = {"id": "design", "handler": "agent.design_agent"}


@pytest.mark.parametrize("settings", [ENABLED, {**ENABLED, "tool_protocol": "native"}])
def test_typed_harness_disabled_by_default_and_roundtrips(settings):
    assert not getattr(ModuleConfig(**MODULE).harness, "enabled", False)
    assert ModuleConfig(**MODULE).owner_task_lifecycle is False
    assert ModuleConfig(**MODULE, harness={"enabled": False}).harness.enabled is False
    svc, draft = package_service(), package_payload()
    draft["module_configurations"] = {"design": {"module": {**MODULE, "harness": settings, "owner_task_lifecycle": True}}}
    exported = svc.export_experimental(draft)
    assert exported["ok"], exported
    imported = svc.import_experimental(exported["package"])
    assert imported["draft"]["module_configurations"] == draft["module_configurations"]


@pytest.mark.parametrize("bad", [{"enabled": "false"}, {"enabled": True}, {"extra": True},
    {"context_window_tokens": True}, {"reserved_output_tokens": 0}, {"overhead_tokens": "3"},
    {"enabled": True, "context_window_tokens": 3072}, {"allowed_tools": [1]}, {"tool_protocol": "either"}])
def test_invalid_harness_refused_by_both_config_entrypoints(bad):
    for validate in (lambda: ModuleConfig(**MODULE, harness=bad),
                     lambda: ModuleRuntimeContext(SimpleNamespace(active_backend="vllm"), {**MODULE, "harness": bad}, Stage.DESIGN)):
        with pytest.raises(ValidationError):
            validate()


class Endpoint:
    """Only the transport is replaced. The service performs no network I/O."""
    def __init__(self, serve):
        self.serve = serve
        self.calls = []
        self._endpoint_routes = {name: {"provider": "vllm", "model": "same-model",
            "base_url": f"https://{name}.invalid/v1", "access_token": "private-test-token"}
            for name in ("alpha", "beta", "gamma", "fallback")}

    async def complete(self, **kwargs):
        if guard := kwargs.get("harness_pre_send"):
            guard()
        self.calls.append(deepcopy(kwargs))
        response = await self.serve(kwargs)
        if isinstance(response, Exception):
            raise response
        if response == "mock":
            return SimpleNamespace(text="{}", model="same-model", raw={"mock": True})
        return SimpleNamespace(text=json.dumps(response), model="same-model", raw={})


def base_context(tmp_path, endpoint):
    router = ModelRouter({"models": {"worker": {"primary": "endpoint:alpha", "fallback": "endpoint:fallback"}},
                          "task_routes": {"design_reasoning": "worker"}})
    base = AgentContext(router, endpoint, endpoint, None, None, None, None,
                        artifact_run_root=str(tmp_path), llm_lease=LLMLeaseCoordinator())
    base.harness_coordinator = HarnessCoordinator(max_tasks=2)
    return base


def module_context(base, state, events, *, settings=ENABLED, name="alpha", rename=False):
    graph = default_design_execution_graph()
    if rename:
        node = next(n for n in graph["nodes"] if n["handler"] == "design.decide")
        old, node["id"] = node["id"], "observe_and_choose"
        for edge in graph["edges"]:
            for key in ("source", "target"):
                if edge[key] == old:
                    edge[key] = node["id"]
    config = {**MODULE, "llm": {"backend": "vllm", "model": f"endpoint:{name}"}, "execution_graph": graph,
              "prompt": {"system": "controlled system", "developer": "controlled guidance"}}
    if settings is not None:
        config["harness"] = deepcopy(settings)
    return ModuleRuntimeContext(base, config, Stage.DESIGN, state=state, execution_event_emitter=events.append)


def state_named(name):
    state = state_for_test()
    state.run_id = name
    state.run_metadata["knowledge"] = {"summary": "Earlier shell disconnected."}
    state.run_metadata["orchestrator_design_contract"] = {"requested_parameters": {"cell_size_mm": 6.0, "wall_thickness_mm": 0.8}}
    return state


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["finalizer", "observer"])
async def test_finalized_graph_observer_cannot_publish_superseded_ready(tmp_path, monkeypatch, boundary):
    state, events = state_named("publication"), []
    async def serve(_):
        return request("accept_candidate", "cand-1-01")
    ctx = module_context(base_context(tmp_path, Endpoint(serve)), state, events)
    agent = DesignAgent()
    if boundary == "finalizer":
        from utils import compute_pool
        monkeypatch.setattr(compute_pool, "compute_enabled", lambda: True)
        finalize = agent._finalize_design_payload_async
        async def yielding_finalize(*args):
            payload = await finalize(*args)
            await asyncio.sleep(0)
            state.current_experiment_spec = deepcopy(NEW_SPEC)
            return payload
        monkeypatch.setattr(agent, "_finalize_design_payload_async", yielding_finalize)
    def emit(event):
        events.append(event)
        if (boundary == "observer" and event["type"] == "execution.node.completed"
                and event["payload"]["handler"] == "design.finalize"):
            state.current_experiment_spec = deepcopy(NEW_SPEC)
    ctx._execution_event_emitter = emit
    with pytest.raises(ValueError, match="Design inputs changed"):
        await agent.run(state, ctx)
    assert state.current_experiment_spec == NEW_SPEC
    assert not state.run_metadata.get("lhs_designed_candidates")
    assert "design.candidate_ready" not in [e["type"] for e in events]
    completions = [e["payload"]["handler"] for e in events if e["type"] == "execution.node.completed"]
    assert ("design.finalize" in completions) == (boundary == "observer")


@pytest.mark.asyncio
@pytest.mark.parametrize("supersede", [True, False])
async def test_design_owner_commits_and_publishes_only_current_artifact_result(tmp_path, supersede):
    from agents.registry import AgentRegistry
    from logging_system.structured_logger import StructuredLogger
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    state = state_named("owner-merge")
    async def serve(_):
        return request("accept_candidate", "cand-1-01")
    endpoint, registry = Endpoint(serve), AgentRegistry()
    registry.register(DesignAgent())
    base = base_context(tmp_path, endpoint)
    module = module_context(base, state, []).runtime_module_config()
    loop = LangGraphRunLoop(state=state, agent_registry=registry, orchestrator_agent_name="orchestrator_agent",
        ctx=base, logger=StructuredLogger(tmp_path / "events.jsonl", tmp_path / "summary.log"),
        run_orchestrator_before_design=False, max_retry_per_stage=0)
    loop._module_configs["design"] = module
    loop._supervision_declared = False  # No separate supervisor/model in this owner-merge fixture.
    original = loop._register_runtime_artifacts_async
    at_registration = []
    observed_statuses = []
    record_gate = loop._record_guardian_gate_result
    async def observe_gate(gate):
        if at_registration:
            observed_statuses.append(state.agent_status["design_agent"].success)
        await record_gate(gate)
    loop._record_guardian_gate_result = observe_gate
    published = []
    emit = loop._emit_execution_event
    async def observe(event):
        if event["type"] == "design.candidate_ready":
            published.append(state.current_experiment_spec.get("candidate_id"))
        await emit(event)
    loop._emit_execution_event = observe
    async def register(stage, name, data):
        out = await original(stage, name, data)
        at_registration.append((data["experiment_spec"]["candidate_id"],
                                bool(state.run_metadata.get("lhs_designed_candidates"))))
        if supersede:
            state.current_experiment_spec = deepcopy(NEW_SPEC)
        return out
    loop._register_runtime_artifacts_async = register
    await loop._execute_agent_stage(Stage.DESIGN)
    assert at_registration == [("cand-1-01", False)]
    assert len(endpoint.calls) == 1
    if supersede:
        assert state.current_experiment_spec == NEW_SPEC
        assert not state.run_metadata.get("lhs_designed_candidates")
        assert not state.run_metadata.get("design_handoff_packet")
        assert state.agent_status["design_agent"].success is not True
        assert True not in observed_statuses
        assert published == []
    else:
        assert state.current_experiment_spec["candidate_id"] == "cand-1-01"
        assert [row["candidate_id"] for row in state.run_metadata["lhs_designed_candidates"]] == ["cand-1-01"]
        assert published == ["cand-1-01"]


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary,expected", [("queued", 0), ("wire", 0), ("inspect", 1)])
async def test_obsolete_session_stops_at_next_admission_or_wire(tmp_path, monkeypatch, boundary, expected):
    from agents.design import decision
    state, delivered, uses = state_named("obsolete-session"), [], []
    mark = decision.mark_reference_delivered
    def record(ctx, ref):
        delivered.append(True)
        return mark(ctx, ref)
    monkeypatch.setattr(decision, "mark_reference_delivered", record)
    use = decision.record_reference_use
    def record_use(ctx, reference, reason):
        uses.append(True)
        return use(ctx, reference, reason)
    monkeypatch.setattr(decision, "record_reference_use", record_use)
    entered, release = asyncio.Event(), asyncio.Event()
    async def serve(call):
        if call["model"] == "endpoint:beta":
            entered.set()
            await release.wait()
            return request("return_to_owner")
        if boundary == "inspect" and len(endpoint.calls) == 1:
            state.current_experiment_spec = deepcopy(NEW_SPEC)
            return request("inspect_history")
        return request("accept_candidate", "cand-1-01")
    class DelayedEndpoint(Endpoint):
        async def complete(self, **kwargs):
            if boundary == "wire":
                state.current_experiment_spec = deepcopy(NEW_SPEC)
            return await super().complete(**kwargs)
    endpoint = DelayedEndpoint(serve)
    base = base_context(tmp_path, endpoint)
    base.harness_coordinator = HarnessCoordinator(max_tasks=1)
    ctx = module_context(base, state, [])
    queued = asyncio.Event()
    def emit(event):
        if event["type"] == "execution.task.queued":
            queued.set()
    ctx._execution_event_emitter = emit
    if boundary == "queued":
        holder_state = state_named("holder")
        holder = asyncio.create_task(DesignAgent().run(holder_state, module_context(base, holder_state, [], name="beta")))
        await asyncio.wait_for(entered.wait(), 2)
    task = asyncio.create_task(DesignAgent().run(state, ctx))
    if boundary == "queued":
        try:
            await asyncio.wait_for(queued.wait(), 2)
            state.current_experiment_spec = deepcopy(NEW_SPEC)
        finally:
            release.set()
            await holder
    with pytest.raises(ValueError, match="Design inputs changed"):
        await task
    assert len([c for c in endpoint.calls if c["model"] == "endpoint:alpha"]) == expected
    assert len(delivered) == expected + int(boundary == "queued")
    assert len(uses) == int(boundary == "queued")  # Only the non-superseded holder may use a response.


@pytest.mark.asyncio
async def test_initial_missing_route_reaches_real_owner_review_without_task(tmp_path):
    state, endpoint, events = state_named("no-route"), Endpoint(None), []
    del endpoint._endpoint_routes["alpha"]
    result = await DesignAgent().run(state, module_context(base_context(tmp_path, endpoint), state, events))
    assert result.success is False and "experiment_spec" not in result.data
    decision = result.data["design_decision"]
    assert decision["failure_code"] == "DESIGN_DECISION_INVALID" and decision["llm_used"] is False
    assert decision["trace"] == [] and "harness_task" not in decision and not endpoint.calls
    assert [e["payload"]["handler"] for e in events if e["type"] == "execution.node.completed"] == [
        "design.prepare", "design.decide", "design.review_result"]
    assert not any(e["type"].startswith("execution.task.") for e in events)
    assert "private-test-token" not in json.dumps(result.data)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [OSError, asyncio.CancelledError])
async def test_initial_system_fault_is_not_a_model_review(tmp_path, fault):
    state, endpoint, events = state_named("pin-fault"), Endpoint(None), []
    ctx = module_context(base_context(tmp_path, endpoint), state, events)
    def unavailable():
        raise fault("injected resolver system fault")
    ctx.harness_decision_endpoint = unavailable
    with pytest.raises(fault):
        await DesignAgent().run(state, ctx)
    assert not endpoint.calls
    assert not any(e["type"].startswith("execution.task.") for e in events)


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", ["accept_candidate", "return_to_owner"])
async def test_real_owner_graph_preserves_rounds_and_publishes_only_decision_tasks(tmp_path, terminal):
    async def run(enabled):
        replies = iter([request("inspect_history"), request(terminal, "cand-1-01" if terminal == "accept_candidate" else None)])
        async def serve(_):
            return next(replies)
        endpoint, state, events = Endpoint(serve), state_named("owner-run"), []
        base = base_context(tmp_path / str(enabled), endpoint)
        ctx = module_context(base, state, events, settings=ENABLED if enabled else None, rename=True)
        result = await DesignAgent().run(state, ctx)
        return result, events, endpoint.calls

    legacy, old_events, old_calls = await run(False)
    enabled, events, calls = await run(True)
    assert enabled.success == legacy.success == (terminal == "accept_candidate")
    archive = legacy.data["artifact_execution"]
    assert archive["agent"] == "design_agent" and archive["stage"] == "design"
    assert archive["run_id"] == "owner-run" and archive["loop_number"] == 1
    assert archive["status"] == ("completed" if legacy.success else "failed")
    assert {k: v for k, v in archive.items() if k != "execution_id"} == {
        k: v for k, v in enabled.data["artifact_execution"].items() if k != "execution_id"}
    assert "_owner_input_revision" not in json.dumps(enabled.data)
    if enabled.success:
        assert enabled.data["experiment_spec"]["wall_thickness_mm"] == 0.8
    else:
        assert "experiment_spec" not in enabled.data
    decision = enabled.data["design_decision"]
    assert decision["trace"] == legacy.data["design_decision"]["trace"]
    assert "Earlier shell disconnected" in str(decision["trace"][0]["result"])
    assert [(c["system_prompt"], c["user_prompt"]) for c in calls] == [(c["system_prompt"], c["user_prompt"]) for c in old_calls]
    assert len(calls) == 2 and all(c["metadata"]["max_tokens"] == 2048 for c in calls)
    assert "max_tokens" not in old_calls[0]["metadata"]
    assert not any(e["type"].startswith("execution.task.") for e in old_events)
    task = [e for e in events if e["type"].startswith("execution.task.")]
    assert [e["type"] for e in task] == ["execution.task.queued", "execution.task.running", "execution.task.completed"]
    graph_event = next(e["payload"] for e in events if e["type"] == "execution.node.started" and e["payload"]["node_id"] == "observe_and_choose")
    for event in task:
        for key in ("node_id", "invocation_id", "module_id", "graph_revision", "loop_index", "run_id"):
            assert event["payload"][key] == graph_event[key]
    receipt = enabled.data["design_report"]["design_decision"]["harness_task"]
    assert [e["payload"]["node_id"] for e in events if e["type"] == "execution.node.completed"] == [
        "prepare", "observe_and_choose", "finalize" if enabled.success else "owner_review"]
    assert receipt["task_id"] == task[-1]["payload"]["task_id"]
    snapshots = load_task_snapshots(tmp_path / "True" / "owner-run" / "harness")
    assert snapshots[0]["task_id"] == receipt["task_id"]
    assert "private-test-token" not in str((receipt, task, snapshots))


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [[], ["printer.start"], ["inspect_history", "printer.start"]])
async def test_bad_allowlist_never_enters_transport(tmp_path, tools):
    async def serve(_):
        return request("return_to_owner")
    endpoint, state = Endpoint(serve), state_named("bad-tools")
    result = await DesignAgent().run(state, module_context(base_context(tmp_path, endpoint), state, [],
        settings={**ENABLED, "allowed_tools": tools}))
    assert not endpoint.calls and result.data["failure_code"] == "DESIGN_DECISION_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("module", [False, True])
async def test_full_rendered_budget_rejection_never_touches_either_endpoint(tmp_path, module):
    async def serve(_):
        return request("return_to_owner")
    endpoint = Endpoint(serve)
    base = base_context(tmp_path, endpoint)
    ctx = module_context(base, state_named("budget"), []) if module else base
    with harness_request_budget(ContextBudget(6, 2, 2)):
        with pytest.raises(ContextBudgetExceeded):
            await ctx.complete("design_reasoning", "x")
    assert endpoint.calls == []


@pytest.mark.asyncio
async def test_two_independent_endpoint_sessions_and_a_queued_third(tmp_path):
    entered = {name: asyncio.Event() for name in ("alpha", "beta", "gamma")}
    release = asyncio.Event()
    async def serve(call):
        name = call["model"].split(":")[1]
        assert f"goal-{name}" in call["user_prompt"]
        entered[name].set()
        await release.wait()
        return request("return_to_owner", reason=f"owner-{name}")
    endpoint = Endpoint(serve)
    base = base_context(tmp_path, endpoint)
    tasks, events = {}, {}
    async def start(name):
        state = state_named(name)
        state.active_goal = f"goal-{name}"
        events[name] = []
        return await DesignAgent().run(state, module_context(base, state, events[name], name=name))
    try:
        for name in ("alpha", "beta"):
            tasks[name] = asyncio.create_task(start(name))
            await asyncio.wait_for(entered[name].wait(), 2)
        tasks["gamma"] = asyncio.create_task(start("gamma"))
        for _ in range(50):
            if base.harness_coordinator.status()["queued_count"]:
                break
            await asyncio.sleep(0)
        assert base.harness_coordinator.status() == {"active_count": 2, "max_tasks": 2, "queued_count": 1}
        assert base.llm_lease.status()["active_count"] == 2
        assert not entered["gamma"].is_set()
        tasks["alpha"].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks["alpha"]
        await asyncio.wait_for(entered["gamma"].wait(), 2)
        release.set()
        for name in ("beta", "gamma"):
            decision = (await tasks[name]).data["design_decision"]
            assert decision["reason"] == f"owner-{name}"
            assert decision["harness_task"]["run_id"] == name
    finally:
        release.set()
        await asyncio.gather(*tasks.values(), return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["mock", "expired", "round_limit", "not_allowed", "rewrite", "changed_endpoint", "deterministic"])
async def test_adopted_owner_preserves_fail_closed_contracts(tmp_path, case):
    state = state_named("edge-case")
    settings, events = deepcopy(ENABLED), []
    if case == "round_limit":
        state.run_metadata["design_decision_settings"] = {"max_calls": 1}
    if case == "not_allowed":
        settings["allowed_tools"] = ["inspect_history"]
    async def serve(_):
        if case in {"changed_endpoint", "round_limit"}:
            if case == "changed_endpoint":
                endpoint._endpoint_routes["alpha"]["access_token"] = "rotated"
            return request("inspect_history")
        if case == "rewrite":
            return request("accept_candidate", "cand-1-01", arguments={"candidate_id": "cand-1-01", "wall_thickness_mm": 7})
        if case == "expired":
            raise TimeoutError("synthetic endpoint timeout")
        if case == "mock":
            return "mock"
        return request("accept_candidate", "cand-1-01")
    endpoint = Endpoint(serve)
    base = base_context(tmp_path, endpoint)
    if case == "deterministic":
        base.force_real_llm_in_test = False
    ctx = module_context(base, state, events, settings=settings)
    result = await DesignAgent().run(state, ctx)
    if case == "deterministic":
        assert not endpoint.calls and not any(e["type"].startswith("execution.task.") for e in events)
        assert result.data["design_decision"]["status"] == "deterministic_test"
    else:
        assert not result.success and "experiment_spec" not in result.data
        assert len(endpoint.calls) == 1
        code = {"expired": "DESIGN_DECISION_TIMEOUT", "round_limit": "DESIGN_DECISION_BUDGET_EXHAUSTED"}
        assert result.data["failure_code"] == code.get(case, "DESIGN_DECISION_INVALID")


@pytest.mark.asyncio
async def test_scoped_knowledge_is_delivered_only_at_admitted_egress(tmp_path):
    from knowledge.context_service import KnowledgeContextService, KnowledgePrincipal
    async def serve(call):
        assert "wiki:design-role" in call["user_prompt"]
        return request("return_to_owner", reason="Based on wiki:design-role.")
    endpoint = Endpoint(serve)
    base = base_context(tmp_path, endpoint)
    corpus = tmp_path / "wiki"
    corpus.mkdir()
    source = b"Reviewed fixture: Design owns candidate selection."
    (tmp_path / "source").write_bytes(source)
    metadata = {"topic_id": "design-role", "owner": "design_agent", "source_refs": ["source"],
                "source_revision": {"source": hashlib.sha256(source).hexdigest()}, "status": "reviewed",
                "applicability": "Design role fixture", "verified_at": "2026-12-07"}
    (corpus / "design-role.md").write_text("---\n" + json.dumps(metadata) +
        "\n---\n# Design role\n## Runtime decision reference\nDesign reviews candidate evidence.\n")
    base.knowledge_service = KnowledgeContextService(tmp_path, tmp_path / "knowledge",
        wiki_corpus_root=corpus, wiki_source_root=tmp_path)
    base.knowledge_principal = KnowledgePrincipal("fixture", run_ids=frozenset({"read", "denied"}))
    for name, window in (("read", 100000), ("denied", 3073)):
        state = state_named(name)
        result = await DesignAgent().run(state, module_context(base, state, [],
            settings={**ENABLED, "context_window_tokens": window}))
        receipt = result.data["design_decision"]["knowledge_delivery"]
        if name == "read":
            assert receipt["used_citation_ids"] == ["wiki:design-role"], receipt
        else:
            assert receipt["stage"] == "retrieved"
    assert len(endpoint.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [None, "credentials", "manager", "target"])
async def test_managed_resolution_revalidated_at_wire_without_forcing_static_url(tmp_path, monkeypatch, change):
    import httpx
    from backends.nemoclaw_vllm_runtime import ManagedVLLMModel, NemoClawVLLMRuntime
    from backends.vllm_client import VLLMBackend
    manager = NemoClawVLLMRuntime(enabled=True, cluster_container="fixture", namespace="fixture",
        models={"target-a": ManagedVLLMModel("deployment-a", 2000)})
    backend = VLLMBackend(nemoclaw_runtime=manager)
    row = {"provider": "vllm", "model": "served", "base_url": "http://registered.invalid/v1",
           "management_id": "target-a", "access_token": "synthetic-token"}
    backend._endpoint_routes = {"alpha": row}
    async def host():
        if change == "credentials":
            row["access_token"] = "rotated"
        elif change == "manager":
            backend._nemoclaw_runtime = None
        elif change == "target":
            manager._models["target-a"] = ManagedVLLMModel("replacement", 3000)
        return "192.0.2.10"
    monkeypatch.setattr(manager, "_resolve_node_host", host)
    posts = []
    async def post(self, url, **kwargs):
        posts.append((url, kwargs["json"]["model"], kwargs["json"]["max_tokens"]))
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "choices": [{"message": {"content": json.dumps(request("return_to_owner"))}}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    state = state_named("managed")
    result = await DesignAgent().run(state, module_context(base_context(tmp_path, backend), state, []))
    if change is None:
        assert posts == [("http://192.0.2.10:2000/v1/chat/completions", "served", 2048)]
        assert result.data["design_decision"]["status"] == "returned"
    else:
        assert posts == [] and result.data["failure_code"] == "DESIGN_DECISION_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["none", "endpoint_change", "cycle_change", "http_failure"])
async def test_inherited_openai_priority_checks_actual_egress_never_crosses_fallback(tmp_path, monkeypatch, fault):
    import httpx
    from backends.openai_client import OpenAIBackend
    state, events, posts = state_named("api-route"), [], []
    async def no_fallback(_):
        pytest.fail("A pinned session cannot retry on another provider")
    base = base_context(tmp_path, Endpoint(no_fallback))
    api = OpenAIBackend(api_key="synthetic-token")
    api._endpoint_routes = {"alpha": {"provider": "openai", "model": "api-served", "base_url": "https://api.invalid/v1",
                                      "access_token": "test-registration-token"}}
    base.backend_fallbacks["vllm"] = "openai"
    base.fallback_backends["vllm"] = api
    ctx = ModuleRuntimeContext(base, {**MODULE, "harness": ENABLED}, Stage.DESIGN,
                               state=state, execution_event_emitter=events.append)
    enter = httpx.AsyncClient.__aenter__
    async def enter_client(client):
        if fault == "endpoint_change":
            api._endpoint_routes["alpha"]["base_url"] = "https://changed.invalid/v1"
        elif fault == "cycle_change":
            state.loop_count += 1
        return await enter(client)
    async def post(self, url, **kwargs):
        posts.append((url, kwargs["json"]["model"], kwargs["json"]["max_completion_tokens"]))
        if fault == "http_failure":
            raise OSError("synthetic transport failure")
        return httpx.Response(200, request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": json.dumps(request("return_to_owner"))}}]})
    monkeypatch.setattr(httpx.AsyncClient, "__aenter__", enter_client)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    if fault == "cycle_change":
        with pytest.raises(ValueError, match="cycle"):
            await DesignAgent().run(state, ctx)
    else:
        result = await DesignAgent().run(state, ctx)
        assert result.data["design_decision"]["status"] == ("returned" if fault == "none" else "failed")
    assert posts == ([] if fault in {"endpoint_change", "cycle_change"} else [
        ("https://api.invalid/v1/chat/completions", "api-served", 2048)])
    assert not base.primary_backend.calls


@pytest.mark.asyncio
async def test_no_escaped_journal_no_uncoordinated_run(tmp_path):
    async def no_send(_):
        pytest.fail("Invalid admission must not contact a model")
    state, endpoint = state_named("path-check"), Endpoint(no_send)
    root, outside = tmp_path / "runs", tmp_path / "outside"
    (root / state.run_id).mkdir(parents=True)
    outside.mkdir()
    (root / state.run_id / "harness").symlink_to(outside, target_is_directory=True)
    base = base_context(root, endpoint)
    ctx = module_context(base, state, [])
    with pytest.raises(ValueError, match="journal"):
        await DesignAgent().run(state, ctx)
    assert not list(outside.iterdir())
    base.harness_coordinator = None
    with pytest.raises(ValueError, match="coordinator"):
        await DesignAgent().run(state, ctx)


@pytest.mark.asyncio
async def test_base_completion_keeps_smaller_cap_and_copied_operation_context_expires(tmp_path):
    from contextvars import copy_context
    from agents.execution_graph import (ExecutionCatalog, ExecutionOperation, OperationResult, compile_execution_graph,
                                        current_execution_identity, run_execution_graph)
    from agents.harness.integration import run_module_decision
    from agents.harness.tasks import TaskScope
    async def serve(_):
        return request("return_to_owner")
    endpoint, state, identities = Endpoint(serve), state_named("base-consumer"), []
    base = base_context(tmp_path, endpoint)
    ctx = module_context(base, state, [])

    async def operation(state, ctx, scratch, config):
        identities.append(copy_context())
        identity = current_execution_identity()
        scope = TaskScope(**identity, input_revision="fixture-v1")
        async def worker(task):
            await base.complete("design_reasoning", task.payload["text"], reference_check=lambda: None)
            return {"received": True}
        got = await run_module_decision(ctx, scope=scope, payload={"text": "one call"}, worker=worker)
        return OperationResult("next", {"report": got})

    graph = {"schema": "ax4lab.execution_graph.v1", "entry": "owner", "terminals": ["owner"], "edges": [],
             "nodes": [{"id": "owner", "handler": "fixture.decide", "label": "owner", "area": "high"}]}
    catalog = ExecutionCatalog("design", (ExecutionOperation("fixture.decide", operation, produces=("report",)),))
    result = await run_execution_graph(compile_execution_graph(graph, catalog), state, ctx)
    assert result.outputs["report"]["harness_task"]["node_id"] == "owner"
    assert endpoint.calls[0]["metadata"]["max_tokens"] == 640
    assert current_execution_identity() is None
    assert identities[0].run(current_execution_identity) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["after_prepare", "inference", "before_finalize"])
async def test_superseded_experiment_spec_cannot_reach_finalization(tmp_path, boundary):
    from agents.design.execution import execute_design_graph
    state = state_named("superseded")
    entered, release, events = asyncio.Event(), asyncio.Event(), []
    def revise():
        state.current_experiment_spec = {"constraints": {"max_specimen_size_mm": [1, 1, 1]}}
    async def serve(call):
        if boundary == "inference":
            entered.set()
            await release.wait()
        return request("accept_candidate", "cand-1-01")
    def emit(event):
        events.append(event)
        if event["type"] == "execution.node.completed":
            if (boundary, event["payload"]["handler"]) in {
                    ("after_prepare", "design.prepare"), ("before_finalize", "design.decide")}:
                revise()
    ctx = module_context(base_context(tmp_path, Endpoint(serve)), state, [])
    task = asyncio.create_task(execute_design_graph(DesignAgent(), state, ctx, emit=emit))
    if boundary == "inference":
        await asyncio.wait_for(entered.wait(), 2)
        revise()
        release.set()
    with pytest.raises(ValueError, match="Design inputs changed"):
        await task
    assert not any(e["type"] == "execution.node.completed" and e["payload"]["handler"] == "design.finalize"
                   for e in events)


@pytest.mark.asyncio
async def test_last_model_response_is_not_an_authorization_after_route_change(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    state, events = state_named("last-response"), []
    async def serve(call):
        entered.set()
        await release.wait()
        return request("accept_candidate", "cand-1-01")
    endpoint = Endpoint(serve)
    task = asyncio.create_task(DesignAgent().run(state, module_context(base_context(tmp_path, endpoint), state, events)))
    await asyncio.wait_for(entered.wait(), 2)
    endpoint._endpoint_routes["alpha"]["model"] = "replacement-model"
    release.set()
    result = await task
    assert not result.success and "experiment_spec" not in result.data
    assert result.data["design_decision"]["failure_code"] == "DESIGN_DECISION_INVALID"
    assert result.data["design_decision"]["harness_task"]["status"] == "failed"
    assert len(endpoint.calls) == 1


@pytest.mark.asyncio
async def test_public_binding_revision_tracks_destination_without_tracking_credentials(tmp_path):
    async def serve(call):
        return request("return_to_owner")
    endpoint = Endpoint(serve)
    base = base_context(tmp_path, endpoint)
    row = endpoint._endpoint_routes["alpha"]
    async def revision():
        state = state_named("revision")
        result = await DesignAgent().run(state, module_context(base, state, []))
        return result.data["design_decision"]["harness_task"]["endpoint_revision"]
    first = await revision()
    assert first and await revision() == first
    row["access_token"] = "different-secret"
    assert await revision() == first
    row["base_url"] = "https://beta.invalid/v1"
    moved = await revision()
    assert moved != first and "invalid" not in moved and "secret" not in moved


@pytest.mark.asyncio
async def test_rotated_journal_directory_never_receives_old_session_records(tmp_path):
    from agents.design.execution import execute_design_graph
    state, events = state_named("rotation"), []
    entered, release = asyncio.Event(), asyncio.Event()
    async def serve(_):
        entered.set()
        await release.wait()
        return request("return_to_owner")
    base = base_context(tmp_path, Endpoint(serve))
    ctx = module_context(base, state, events)
    task = asyncio.create_task(execute_design_graph(DesignAgent(), state, ctx))
    await asyncio.wait_for(entered.wait(), 2)
    directory = tmp_path / state.run_id / "harness"
    retained = directory.with_name("previous")
    directory.rename(retained)
    directory.mkdir()
    release.set()
    with pytest.raises(RuntimeError, match="journal"):
        await task
    assert list(directory.iterdir()) == []
    assert load_task_snapshots(retained)[0]["status"] == "interrupted"
    assert events[-1]["payload"]["journal_status"] == "unconfirmed"
