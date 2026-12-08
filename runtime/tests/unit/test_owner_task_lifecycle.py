"""Owner admission exercises the graph, its typed return and the real coordinator."""
import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentResult
from agents.execution_graph import (ExecutionCatalog, ExecutionOperation, OperationResult,
    compile_execution_graph, run_execution_graph)
from agents.harness import tasks
from graphs.schema import load_module_config
from orchestrator.langgraph_runtime import ModuleRuntimeContext
from orchestrator.state import Stage
from test_agent_harness_integration import (DesignAgent, Endpoint, base_context, module_context,
    request, state_named)
from test_agent_harness_tasks import spin_until


OWNERS = ("design", "specimen", "vision", "manipulation", "equipment", "analysis", "knowledge",
          "bo", "orchestrator", "guardian")
ROOT = Path(__file__).resolve().parents[2]


def graph(owner, operation):
    return compile_execution_graph({"schema": "ax4lab.execution_graph.v1", "entry": "tick",
        "nodes": [{"id": "tick", "area": "middle", "handler": "fixture.tick"}],
        "edges": [], "terminals": ["tick"]}, ExecutionCatalog(owner,
        (ExecutionOperation("fixture.tick", operation, produces=("agent_result",)),)))


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", OWNERS)
async def test_installed_owner_tracks_original_graph_tick_without_model_or_payload(tmp_path, owner):
    state, events = state_named("tick"), []
    module = load_module_config(ROOT / "graphs/modules" / owner / "module.yaml").model_dump()
    module.pop("llm", None)  # no model registered or needed by this operation
    base = base_context(tmp_path, None)
    ctx = ModuleRuntimeContext(base, module, Stage.DESIGN, state=state)
    expected = AgentResult(False, "pending", {"private": object()}, "wait for operator")
    owner_task = asyncio.current_task()
    async def tick(state, ctx, scope, config):
        assert asyncio.current_task() is owner_task
        return OperationResult(outputs={"agent_result": expected})
    result = await run_execution_graph(graph(owner, tick), state, ctx, emit=events.append)
    assert result.result is expected and result.result.next_hint == "wait for operator"
    task = [e["payload"] for e in events if e["type"].startswith("execution.task.")]
    assert [r["status"] for r in task] == ["queued", "running", "completed"]
    trace = next(e["payload"] for e in events if e["type"] == "execution.graph.started")
    assert all(task[-1][key] == trace[key] for key in ("invocation_id", "module_id", "run_id", "loop_index", "graph_revision"))
    assert task[-1]["parent_task_id"] is None and "private" not in str(task)


@pytest.mark.asyncio
async def test_design_decision_has_own_node_scope_receipt_and_one_slot_parent(tmp_path):
    async def serve(_):
        return request("accept_candidate", "cand-1-01")
    endpoint, state, events = Endpoint(serve), state_named("nested"), []
    base = base_context(tmp_path, endpoint)
    base.harness_coordinator = tasks.HarnessCoordinator(1)
    config = module_context(base, state, [], rename=True).runtime_module_config()
    ctx = ModuleRuntimeContext(base, {**config, "owner_task_lifecycle": True}, Stage.DESIGN,
        state=state, execution_event_emitter=events.append)
    async with asyncio.timeout(3):
        result = await DesignAgent().run(state, ctx)
    assert result.success and len(endpoint.calls) == 1
    child = result.data["design_decision"]["harness_task"]
    assert child["parent_task_id"] and child["node_id"] == "observe_and_choose"
    parent = base.harness_coordinator.snapshot(child["parent_task_id"])
    assert parent["status"] == "completed" and parent["invocation_id"] == child["invocation_id"]
    assert child["endpoint_ref"] == "endpoint:alpha" and "endpoint_ref" not in parent


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["configured", "fallback", "typed", "explicit"])
async def test_queued_bo_settings_are_bound_to_the_entry_point(tmp_path, monkeypatch, source):
    from agents.bo.agent import BOAgent
    state, base, events = state_named("queued-bo"), base_context(tmp_path, None), []
    pool = base.harness_coordinator = tasks.HarnessCoordinator(1)
    ctx = ModuleRuntimeContext(base, {"id": "bo", "owner_task_lifecycle": True},
                               Stage.BO, state=state, execution_event_emitter=events.append)
    key = "bo_agent" if source == "fallback" else "bo_settings"
    state.run_metadata[key] = {"strategy": "bo", "budget": 1}
    explicit = {"strategy": "grid", "budget": 3}
    observed = []
    expected = AgentResult(True, "explicit settings reached the BO task", {})

    async def record_settings(self, state, ctx, settings):
        observed.append(settings)
        return expected

    monkeypatch.setattr(BOAgent, "_run_task", record_settings)
    release = asyncio.Event()
    held = asyncio.create_task(pool.run_owner(SCOPE, lambda _: release.wait()))
    try:
        await spin_until(lambda: pool.status()["active_count"] == 1)
        agent = BOAgent()
        call = (agent.run_with_settings(state, ctx, explicit) if source == "explicit"
                else agent.run(state, ctx))
        job = asyncio.create_task(call)
        await spin_until(lambda: pool.status()["queued_count"] == 1)
        state.run_metadata[key]["budget"] = True if source == "typed" else 7
        release.set()
        if source == "explicit":
            assert await job is expected
            assert observed == [explicit]
        else:
            with pytest.raises(ValueError):
                await job
            assert not observed
            assert not any(e["type"] == "execution.node.started" for e in events)
    finally:
        release.set()
        await held


@pytest.mark.asyncio
async def test_graph_observers_have_no_owner_capability_inline_or_after_await(tmp_path):
    state, base = state_named("observer-boundary"), base_context(tmp_path, None)
    ctx = ModuleRuntimeContext(base, {"id": "analysis", "owner_task_lifecycle": True}, Stage.ANALYSIS, state=state)
    seen, retained = [], []
    async def tick(*_):
        retained.append(tasks.current_task_context())
        return OperationResult(outputs={"agent_result": "done"})
    def observer(event):
        if event["type"] != "execution.node.completed":
            return
        seen.append(tasks.current_task_context())
        async def later():
            await asyncio.sleep(0)
            seen.append(tasks.current_task_context())
            with pytest.raises(RuntimeError):
                await retained[0].run_children([])
        return later()
    result = await run_execution_graph(graph("analysis", tick), state, ctx, emit=observer)
    assert result.result == "done" and retained[0] is not None and seen == [None, None]


SCOPE = tasks.TaskScope("run", 0, "specimen", "invoke", "inputs")


@pytest.mark.asyncio
async def test_queued_cancel_prevents_owner_entry_and_leaves_two_siblings_alone():
    pool, started, release = tasks.HarnessCoordinator(), [], asyncio.Event()
    assert callable(getattr(pool, "run_owner", None))
    async def owner(task):
        started.append(task.scope.loop_index)
        await release.wait()
        return task.scope.loop_index
    jobs = [asyncio.create_task(pool.run_owner(replace(SCOPE, loop_index=i), owner)) for i in range(3)]
    try:
        await spin_until(lambda: pool.status()["queued_count"] == 1 and len(started) == 2)
        queued = next(r for r in pool.task_snapshots_for_run("run") if r["status"] == "queued")
        assert pool.cancel(replace(SCOPE, loop_index=2), queued["task_id"])
        with pytest.raises(asyncio.CancelledError):
            await jobs[-1]
        assert started == [0, 1] and not pool.task_snapshots_for_run("unrelated")
        release.set()
        assert await asyncio.gather(*jobs[:2]) == [0, 1]
    finally:
        release.set()
        await asyncio.gather(*jobs, return_exceptions=True)


@pytest.mark.asyncio
async def test_owner_effect_cancel_rejects_late_return_and_callback_context():
    pool, entered, continued = tasks.HarnessCoordinator(1), asyncio.Event(), []
    assert callable(getattr(pool, "run_owner", None))
    async def external():
        entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            return "late"
    async def inherited():
        return tasks.current_task_context()
    async def run(ctx):
        assert tasks.current_task_context() is ctx
        assert await asyncio.create_task(inherited()) is None
        continued.append(await ctx.wait_for_tool(external(), effectful=True))
    job = asyncio.create_task(pool.run_owner(SCOPE, run))
    await asyncio.wait_for(entered.wait(), 2)
    waiting, = pool.task_snapshots_for_run("run")
    assert waiting["status"] == "waiting_for_tool" and pool.status()["active_count"] == 0
    assert pool.cancel(SCOPE, waiting["task_id"])
    with pytest.raises(asyncio.CancelledError):
        await job
    assert not continued
    assert pool.snapshot(waiting["task_id"])["effect_state"] == "unknown"


@pytest.mark.asyncio
async def test_owner_journal_failure_after_effect_preserves_domain_result(monkeypatch, tmp_path):
    pool, calls, result = tasks.HarnessCoordinator(), [], object()
    assert callable(getattr(pool, "run_owner", None))
    append = tasks.Journal.append
    def unreliable(self, event):
        if calls:
            raise OSError("storage unavailable")
        return append(self, event)
    monkeypatch.setattr(tasks.Journal, "append", unreliable)
    async def tool():
        calls.append(1)
        return result
    async def owner(task):
        return await task.wait_for_tool(tool(), effectful=True)
    assert await pool.run_owner(SCOPE, owner, journal=tmp_path) is result
    snapshot, = pool.task_snapshots_for_run("run")
    assert calls == [1] and snapshot["journal_status"] == "unconfirmed"
    assert snapshot["effect_state"] == "returned"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["input", "state", "binding"])
async def test_replaced_queued_owner_never_starts_graph(tmp_path, changed):
    pool, release, events = tasks.HarnessCoordinator(1), asyncio.Event(), []
    assert callable(getattr(pool, "run_owner", None))
    state = state_named("stale")
    base = base_context(tmp_path, None)
    base.harness_coordinator = pool
    active = [state]
    config = {"id": "guardian", "owner_task_lifecycle": True}
    ctx = ModuleRuntimeContext(base, config, Stage.GUARDIAN, state=state,
        is_current_state=lambda s: active[0] is s)
    async def tick(*_):
        pytest.fail("obsolete invocation dispatched")
    held = asyncio.create_task(pool.run_owner(SCOPE, lambda _: release.wait()))
    try:
        await spin_until(lambda: pool.status()["active_count"] == 1)
        job = asyncio.create_task(run_execution_graph(graph("guardian", tick), state, ctx, emit=events.append))
        await spin_until(lambda: pool.status()["queued_count"] == 1)
        if changed == "input":
            state.current_experiment_spec["candidate_id"] = "replacement"
        elif changed == "state":
            active[0] = state.model_copy(deep=True)
        else:
            ctx._module["owner_task_lifecycle"] = False
        release.set()
        with pytest.raises(ValueError):
            await job
        assert "execution.graph.started" not in [e["type"] for e in events]
    finally:
        release.set()
        await held


@pytest.mark.asyncio
async def test_direct_installed_context_keeps_graph_and_prevents_overlapping_state_writer(tmp_path):
    ctx, events = base_context(tmp_path, None), []
    ctx.paths = SimpleNamespace(runtime_root=ROOT)
    state, entered, release = state_named("direct"), asyncio.Event(), asyncio.Event()
    starts = []
    async def tick(*_):
        starts.append(1)
        entered.set()
        if len(starts) == 1:
            await release.wait()
        return OperationResult(outputs={"agent_result": "done"})
    compiled = graph("vision", tick)
    first = asyncio.create_task(run_execution_graph(compiled, state, ctx, emit=events.append))
    await asyncio.wait_for(entered.wait(), 2)
    try:
        with pytest.raises(ValueError):
            await run_execution_graph(compiled, state, ctx, emit=events.append)
    finally:
        release.set()
        await first
    assert starts == [1]
    assert sum(e["type"] == "execution.task.completed" for e in events) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("superseded", [False, True, "before_finalize", "stop_before_finalize",
                                        "after_prepare", "typed_after_dispatch"])
async def test_specimen_evaluation_is_once_only_owner_wait(tmp_path, monkeypatch, superseded):
    from agents.specimen.agent import SpecimenMakingAgent
    from tests.unit.test_specimen_agent import _CtxStub, _valid_spec
    from orchestrator.state import OrchestratorState
    base = _CtxStub()
    base.active_backend = "vllm"
    base.artifact_run_root, base.harness_coordinator = tmp_path, tasks.HarnessCoordinator()
    base.force_real_llm_in_test = False
    events = []
    state = OrchestratorState(run_id="specimen-wait", experiment_id="offline", stage=Stage.SPECIMEN,
                             current_experiment_spec={**_valid_spec(), "tpms_resolution": 18, "defect_seed": 1})
    evaluations = []
    def observe(event):
        events.append(event)
        if (superseded == "after_prepare" and event["type"] == "execution.node.completed"
                and event["payload"]["handler"] == "specimen.prepare"):
            state.current_experiment_spec = {**state.current_experiment_spec,
                                              "execution_policy": {"printer": "preflight_only"}}
        if event["type"] == "execution.node.started" and event["payload"]["node_id"] == "finalize":
            if superseded == "before_finalize":
                state.current_experiment_spec["specimen_id"] = "replacement-before-finalize"
            if superseded == "stop_before_finalize":
                state.safe_stop_requested = True
    ctx = ModuleRuntimeContext(base, {"id": "specimen", "owner_task_lifecycle": True}, Stage.SPECIMEN,
                               state=state, execution_event_emitter=observe)
    monkeypatch.setattr(SpecimenMakingAgent, "_artifact_dir", lambda *a, **k: tmp_path / "geometry")
    if superseded:
        original = base.tools.call
        def change_intent(name, payload):
            receipt = original(name, payload)
            if name == "experiment.evaluate":
                evaluations.append(payload["execution"]["allow_physical"])
                if superseded == "typed_after_dispatch":
                    state.current_experiment_spec["defect_seed"] = True
            if name == "experiment.evaluate" and superseded is True:
                state.current_experiment_spec["specimen_id"] = "replacement-after-dispatch"
            return receipt
        monkeypatch.setattr(base.tools, "call", change_intent)
        with pytest.raises(ValueError if superseded == "after_prepare" else tasks.OwnerEffectNotReplayable):
            await SpecimenMakingAgent().run(state, ctx)
        assert len(evaluations) == (0 if superseded == "after_prepare" else 1)
        assert not any(e["type"] == "execution.node.completed" and e["payload"]["node_id"] == "finalize"
                       for e in events)
    else:
        result = await SpecimenMakingAgent().run(state, ctx)
        assert result.success
    waits = [e["payload"] for e in events if e["type"] == "execution.task.waiting_for_tool"]
    if superseded == "after_prepare":
        assert not waits
        return
    assert len(waits) == 1 and waits[0]["effect_state"] == "in_flight"
    assert base.harness_coordinator.snapshot(waits[0]["task_id"])["effect_state"] == "returned"


@pytest.mark.asyncio
@pytest.mark.parametrize("record", ["specimen_result", "utm_verifications", "display_preview"])
async def test_queued_equipment_binds_consumed_handoff(tmp_path, record):
    from agents.equipment.agent import LabEquipmentAgent
    from mcp_tools.tool_registry import ToolRegistry
    state, base, events = state_named("queued-equipment"), base_context(tmp_path, None), []
    base.tools = ToolRegistry()
    state.stage = Stage.EQUIPMENT
    state.current_experiment_spec["specimen_id"] = "s1"
    ids = {"run_id": state.run_id, "loop_id": state.loop_count, "specimen_id": "s1"}
    state.run_metadata.update(specimen_result={**ids, "ok": True, "observation_id": "image-a"},
        robot_task_result={**ids, "rollout_session_id": "session"},
        utm_verifications={**ids, "verification_1": {"confirmed": True, "evidence": {
            "session_id": "session", "rollout_stopped": True, "rollout_stop_status": "STOPPED",
            "observation_id": "image-a"}}})
    pool, release = base.harness_coordinator, asyncio.Event()
    ctx = ModuleRuntimeContext(base, {"id": "equipment", "owner_task_lifecycle": True},
                               Stage.EQUIPMENT, state=state, execution_event_emitter=events.append)
    held = [asyncio.create_task(pool.run_owner(replace(SCOPE, loop_index=i), lambda _: release.wait()))
            for i in (0, 1)]
    try:
        await spin_until(lambda: pool.status()["active_count"] == 2)
        job = asyncio.create_task(LabEquipmentAgent().run(state, ctx))
        await spin_until(lambda: pool.status()["queued_count"] == 1)
        if record == "display_preview":
            state.run_metadata["utm_verifications"]["previews"] = ["new-display-locator"]
        else:
            evidence = state.run_metadata[record]
            if record == "utm_verifications":
                evidence = evidence["verification_1"]["evidence"]
            evidence["observation_id"] = "image-b"
        release.set()
        if record == "display_preview":
            # The real owner starts; an empty tool registry keeps it nonactuating.
            assert (await job).data["equipment_result"]["failure_code"] == "EQUIPMENT_WORKER_UNAVAILABLE"
            return
        with pytest.raises(ValueError, match="before admission"):
            await job
        assert not any(e["type"].startswith(("execution.node.", "execution.graph.")) for e in events)
    finally:
        release.set()
        await asyncio.gather(*held)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["lost_response", "terminal_session_change"])
async def test_outer_stage_does_not_retry_effect_with_lost_response(tmp_path, fault):
    from agents.registry import AgentRegistry
    from logging_system.structured_logger import StructuredLogger
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    state = state_named("unsettled")
    calls = []
    async def lost_response():
        calls.append("issued")
        if fault == "lost_response":
            raise OSError("receipt lost")
    async def tick(*_):
        await tasks.current_task_context().wait_for_tool(lost_response(), effectful=True)
        return OperationResult(outputs={"agent_result": AgentResult(True, "returned")})
    async def observer(event):
        if fault == "terminal_session_change" and event["type"] == "execution.task.completed":
            await asyncio.sleep(0)
            state.active_session_id = "replacement"
    class Owner(DesignAgent):
        async def run(self, state, ctx):
            return (await run_execution_graph(graph("design", tick), state, ctx, emit=observer)).result
    registry = AgentRegistry()
    registry.register(Owner())
    loop = LangGraphRunLoop(state=state, agent_registry=registry, orchestrator_agent_name="orchestrator_agent",
        ctx=base_context(tmp_path, None), logger=StructuredLogger(tmp_path / "events.jsonl", tmp_path / "summary.log"),
        run_orchestrator_before_design=False, max_retry_per_stage=2)
    loop._module_configs["design"] = {"id": "design", "handler": "agent.design_agent", "owner_task_lifecycle": True}
    loop._supervision_declared = False
    await loop._execute_agent_stage(Stage.DESIGN)
    assert calls == ["issued"]
    assert state.stage == Stage.ERROR and not state.retry_counters.get("design")


@pytest.mark.asyncio
async def test_cancelled_owner_cannot_fall_through_as_unmanaged_and_dispatch_again():
    pool, started, sent = tasks.HarnessCoordinator(), asyncio.Event(), []
    async def owner(_):
        try:
            started.set()
            await asyncio.Future()
        except asyncio.CancelledError:
            tasks.current_task_context()  # must re-raise, not return a legacy None
            sent.append("second effect")
    job = asyncio.create_task(pool.run_owner(SCOPE, owner))
    await asyncio.wait_for(started.wait(), 2)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", ["no-installation", "explicitly-disabled"])
async def test_noninstalled_and_disabled_contexts_do_not_admit_or_validate_owner(tmp_path, binding):
    ctx, events, state = base_context(tmp_path, None), [], state_named("legacy")
    ctx.paths = SimpleNamespace(runtime_root=tmp_path / "no-installed-source")
    if binding == "explicitly-disabled":
        ctx = ModuleRuntimeContext(ctx, {"id": "guardian", "owner_task_lifecycle": False},
            Stage.GUARDIAN, state=state, current_module=lambda: None)
    async def tick(*_):
        return OperationResult(outputs={"agent_result": object()})
    result = await run_execution_graph(graph("guardian", tick), state, ctx, emit=events.append)
    assert result.result and all(not e["type"].startswith("execution.task.") for e in events)


@pytest.mark.asyncio
async def test_installed_guardian_real_report_without_an_inference_endpoint(tmp_path):
    from agents.core.guardian.agent import GuardianAgent
    from test_guardian_agent import _CtxStub, _state
    ctx, state, events = base_context(tmp_path, None), _state(), []
    health = _CtxStub()
    ctx.failure_memory, ctx.tools = health.failure_memory, health.tools
    module = load_module_config(ROOT / "graphs/modules/guardian/module.yaml").model_dump()
    scoped = ModuleRuntimeContext(ctx, module, Stage.GUARDIAN, state=state,
                                  execution_event_emitter=events.append)
    result = await GuardianAgent().run(state, scoped)
    assert result.data["guardian"]["decision"] == "continue"
    completed, = [e["payload"] for e in events if e["type"] == "execution.task.completed"]
    assert completed["module_id"] == "guardian" and "endpoint_ref" not in completed
