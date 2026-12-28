"""Faults at the native transport and Guardian observation boundaries, without equipment or models."""

import asyncio
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from agents.core.guardian.agent import GuardianAgent
from agents.core.knowledge.runtime_reference import build_execution_reference
from agents.harness import native_runtime
from agents.harness.integration import OwnerEndpointPin, before_harness_send, prepare_backend_call
from agents.harness.projection import project_task_metadata
from agents.harness.tasks import HarnessCoordinator, TaskScope
from agents.harness.turn_trace import TurnTrace
from backends.llm_backend import LLMResponse
from orchestrator.state import Mode
from policies.guardian_recovery import NativeTransportError
from test_guardian_agent import _CtxStub, _state

SCOPE = TaskScope("run-1", 0, "owner", "invocation", "original")
ARGS = {"system_prompt": "role", "user_prompt": "private text", "model": "endpoint:one"}


@pytest.mark.parametrize("mode", [Mode.LIVE, Mode.TEST])
@pytest.mark.parametrize("second,expected,outcome", [
    ({"printer": "ready"}, "pass", "completed"),
    ({"printer": "offline"}, "fail", "failed"),
    (TimeoutError(), "unknown", "failed"),
    ({}, "unknown", "failed"),
])
async def test_observe_again_without_replaying_a_stage(mode, second, expected, outcome):
    state = _state(mode=mode)
    ctx = _CtxStub()
    ctx.tools.call = Mock(side_effect=[TimeoutError("private"), second])
    result = await GuardianAgent().run(state, ctx)
    health = result.data["guardian"]["health_validation"]
    assert health["status"] == expected
    assert health["recovery"] == {
        "cause": "observation_unavailable", "tool": "device.health", "outcome": outcome,
    }
    assert state.run_metadata["guardian_health_observation"]["recovery"] == health["recovery"]
    assert ctx.tools.call.call_count == 2
    assert ctx.tools.call.call_args_list[0] == ctx.tools.call.call_args_list[1]
    assert result.data["guardian"]["action"] == ("safe_stop" if expected == "fail" else "continue")
    assert state.loop_count == 0


@pytest.mark.parametrize("fault", ["reported", "permanent", "stop", "changed", "paused"])
def test_does_not_retry_a_fault_or_superseded_health_request(fault):
    state = _state()

    def read(*_):
        if fault == "reported":
            return {"printer": "fault"}
        if fault == "permanent":
            raise ValueError("bad setup")
        if fault == "stop":
            state.stop_requested = True
        if fault == "changed":
            state.loop_count += 1
        if fault == "paused":
            state.is_paused = True
        raise TimeoutError()

    ctx = _CtxStub()
    ctx.tools.call = Mock(side_effect=read)
    result = GuardianAgent()._resolve_device_health(state, ctx)
    ctx.tools.call.assert_called_once()
    assert "recovery" not in result and result["status"] in {"unknown", "fail"}


@pytest.fixture
def fake_engine(monkeypatch):
    starts = []

    @asynccontextmanager
    async def engine(_binary):
        attempt = len(starts)
        starts.append(attempt)

        async def turn(app, prompt, names):
            assert not names
            if attempt in fail_before:
                raise NativeTransportError("connection lost")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                response = await client.post("/v1/chat/completions", json={
                    "messages": [{"role": "user", "content": prompt}],
                })
            if attempt in fail_after:
                raise NativeTransportError("lost close")
            assert response.status_code == 200 and "accepted" in response.text
            return "accepted"

        yield SimpleNamespace(turn=turn, turns=0)

    monkeypatch.setattr(native_runtime, "engine", engine)
    fail_before, fail_after = set(), set()
    return starts, fail_before, fail_after


@pytest.mark.parametrize("after", [False, True])
async def test_native_replacement_preserves_one_provider_call_and_durable_evidence(fake_engine, after, tmp_path):
    starts, before, delivered = fake_engine
    (delivered if after else before).add(0)
    provider = AsyncMock(return_value=LLMResponse("accepted", "stub"))
    trace, events = TurnTrace(), []

    async def run(_):
        return await native_runtime.run_assignment("vllm", "cli", provider, ARGS)

    with trace.bind():
        result = await HarnessCoordinator().run_owner(SCOPE, run, journal=tmp_path, emit=events.append)
    assert result.text == "accepted" and len(starts) == 2
    provider.assert_awaited_once_with(**ARGS)
    row = project_task_metadata(events[-1])
    assert row["native_sessions"] == row["native_recovery_attempts"] == row["native_recoveries"] == 1
    assert row["guardian_recovery"]["tool"] == ("redeliver_response" if after else "replace_worker")
    assert row["guardian_recovery"]["outcome"] == "completed"
    assert row["native_errors"] == 0
    assert sum(step["kind"] == "model" for step in trace.steps) == 1
    assert "private" not in str(events) and "private" not in str(trace.steps)


async def test_repeated_transport_failure_stops_at_one_attempt(fake_engine):
    starts, before, _ = fake_engine
    before.update((0, 1))
    provider = AsyncMock()
    with pytest.raises(NativeTransportError):
        await native_runtime.run_assignment("vllm", "cli", provider, ARGS)
    assert starts == [0, 1]
    provider.assert_not_awaited()


@pytest.mark.parametrize("error", [httpx.ReadTimeout("partial"), TimeoutError(), ValueError(), asyncio.CancelledError()])
async def test_no_replay_of_inference_or_cancellation(fake_engine, error):
    starts, _, _ = fake_engine
    provider = AsyncMock(side_effect=error)
    with pytest.raises(type(error)):
        await native_runtime.run_assignment("vllm", "cli", provider, ARGS)
    assert starts == [0]
    provider.assert_awaited_once()


async def test_retry_preconnect_only_on_same_binding_with_one_delivery(fake_engine):
    from agents.harness.context import ContextBudget

    starts, _, _ = fake_engine
    registration = {"provider": "vllm", "base_url": "https://one.invalid", "model": "model"}
    backend = SimpleNamespace(_endpoint_routes={"one": registration})
    pin = OwnerEndpointPin(lambda: ("vllm", backend, "endpoint:one"), lambda: None)
    receipt = Mock()

    async def provider(**args):
        args["harness_pre_send"]()
        if len(starts) == 1:
            raise httpx.ConnectTimeout("private")
        return LLMResponse("accepted", "stub")

    with pin.inference(ContextBudget(8192)), before_harness_send(receipt):
        args = dict(ARGS)
        prepare_backend_call("vllm", backend, args)
        result = await native_runtime.run_assignment("vllm", "cli", provider, args)
    assert starts == [0, 1] and result.text == "accepted"
    receipt.assert_called_once()


async def test_only_reuses_reviewed_role_excerpt_for_same_principal_and_invocation():
    service = SimpleNamespace(query=Mock(return_value={
        "status": "ok", "revision": "rev", "items": [
            {"citation_id": "wiki:analysis-role", "corpus": "ax4lab_wiki",
             "content": "## Runtime decision reference\nCheck the current record."},
        ],
    }))
    ctx = SimpleNamespace(knowledge_service=service, active_backend="vllm")
    pool, events = HarnessCoordinator(), []

    async def run(_):
        one = build_execution_reference(ctx, consumer="analysis_agent")
        one["pack"]["items"].clear()
        two = build_execution_reference(ctx, consumer="analysis_agent")
        assert two["pack"]["items"] and one["request_id"] != two["request_id"]
        build_execution_reference(ctx, consumer="bo_agent")

    for _ in range(2):
        await pool.run_owner(SCOPE, run, emit=events.append)
        assert project_task_metadata(events[-1])["context_reuses"] == 1
    assert service.query.call_count == 4


@pytest.mark.skipif(os.getenv("AX4LAB_VERIFY_NATIVE_SESSIONS") != "1", reason="Installed engine required")
async def test_parallel_sessions_reuse_two_processes_then_shutdown_while_waiting():
    from agents.harness.native_engine import shutdown
    from scripts.orchestrator_verification_guard import VerificationGuard

    entered = asyncio.Event()
    barrier = asyncio.Barrier(2)

    async def provider(**kwargs):
        if kwargs["user_prompt"] == "wait":
            entered.set()
            await asyncio.Future()
        await barrier.wait()
        return LLMResponse(kwargs["user_prompt"], "fixture")

    with VerificationGuard() as guard:
        async def send(text):
            return await native_runtime.run_assignment("vllm", guard.engine, provider, {**ARGS, "user_prompt": text})

        try:
            async with asyncio.timeout(40):
                for _ in range(2):
                    results = await asyncio.gather(send("A"), send("B"))
                    assert [r.text for r in results] == ["A", "B"]
                    assert guard.native_starts == 2
                waiting = asyncio.create_task(send("wait"))
                await entered.wait()
                await shutdown()
                with pytest.raises(asyncio.CancelledError):
                    await waiting
                assert guard.native_starts == 2 and not guard.denied
        finally:
            await shutdown()


@pytest.mark.parametrize("mode", [Mode.LIVE, Mode.TEST])
async def test_recovered_task_reaches_guardian_and_the_same_cycle_handoff(mode, fake_engine):
    from dataclasses import replace
    from orchestrator.stage_results import StageResults
    from orchestrator.state import AgentRuntimeStatus

    starts, _, delivered = fake_engine
    delivered.add(0)
    provider = AsyncMock(return_value=LLMResponse("accepted", "fixture"))
    state = _state(mode=mode)
    pool, ctx = HarnessCoordinator(), _CtxStub()
    ctx.harness_coordinator = pool

    async def run(_):
        return await native_runtime.run_assignment("vllm", "cli", provider, ARGS)

    await pool.run_owner(replace(SCOPE, run_id=state.run_id), run)
    guardian = await GuardianAgent().run(state, ctx)
    runtime = StageResults()
    runtime._state = state
    runtime._merge_agent_data(state.stage, guardian.data)
    evidence, = state.run_metadata["guardian"]["recovery_evidence"]
    assert evidence["tool"] == "redeliver_response" and evidence["task_outcome"] == "completed"
    assert evidence["attempts"] == evidence["completed"] == 1
    assert not await runtime._pause_for_guardian_recovery(
        stage=state.stage, status=AgentRuntimeStatus(), result_data=guardian.data,
    )
    assert len(starts) == 2 and provider.await_count == 1
    assert not state.is_paused and state.loop_count == 0
    state.loop_count += 1
    assert "recovery_evidence" not in (await GuardianAgent().run(state, ctx)).data["guardian"]


async def test_duplicate_archive_reads_share_only_one_session_snapshot(monkeypatch):
    from mcp_tools import recorded_review

    read = Mock(wraps=recorded_review.read_record)
    monkeypatch.setattr(recorded_review, "read_record", read)
    tool = next(t for t in recorded_review.TOOLS if t.name == "read_measurement")
    for cycle in (1, 2):
        receipts = {}
        server = recorded_review.create_server({
            "cycle": cycle, "run_id": "run", "stages": {}, "measurement": {"mass_g": cycle},
        }, (tool,), receipts)
        await server.read_resource("ax4lab://recorded/" + tool.owner + "/" + tool.card)
        assert receipts == {}
        for _ in range(2):
            await server.call_tool(tool.name, {})
            assert receipts[tool.name]["data"]["mass_g"] == cycle
        assert read.call_count == cycle


@pytest.mark.skipif(os.getenv("AX4LAB_VERIFY_NATIVE_SESSIONS") != "1", reason="Installed engine required")
@pytest.mark.parametrize("during_mcp", [False, True])
async def test_lost_close_redelivers_exact_proposal_and_only_one_model_result(monkeypatch, during_mcp, caplog):
    from agents.harness.native_engine import Engine, shutdown
    from backends.tool_calling import LLMToolCall, NativeToolRequest
    from scripts.orchestrator_verification_guard import VerificationGuard

    request = NativeToolRequest([{
        "type": "function", "function": {
            "name": "inspect", "parameters": {"type": "object", "properties": {"id": {"type": "string"}}},
        },
    }])
    call = LLMToolCall("original", "inspect", '{"id":"a"}')
    reply = LLMResponse("", "fixture", tool_calls=(call,))
    provider = AsyncMock(return_value=reply)
    turn = Engine.turn
    finishes = []

    async def interrupted(self, *args):
        result = await turn(self, *args)
        finishes.append(self.process.pid)
        if len(finishes) == 1:
            raise NativeTransportError("closed acknowledgement lost")
        return result

    rpc = Engine._rpc

    async def lost_ack(self, method, *args, **kwargs):
        result = await rpc(self, method, *args, **kwargs)
        if method == "session/prompt":
            finishes.append(self.process.pid)
            if len(finishes) == 1:
                raise NativeTransportError("private response")
        return result

    if during_mcp:
        monkeypatch.setattr(Engine, "_rpc", lost_ack)
    else:
        monkeypatch.setattr(Engine, "turn", interrupted)
    with VerificationGuard() as guard:
        try:
            result = await native_runtime.run_assignment(
                "vllm", guard.engine, provider, {**ARGS, "tool_request": request},
            )
            assert result is reply
            assert "error_types=NativeTransportError" in caplog.text
            assert "private response" not in caplog.text
            assert guard.native_starts == len(set(finishes)) == 2
            assert provider.await_count == 1 and not guard.denied
        finally:
            await shutdown()


async def test_provider_change_during_connect_failure_cannot_receive_retry(fake_engine):
    from agents.harness.context import ContextBudget
    from agents.harness.integration import EndpointBindingChanged

    starts, _, _ = fake_engine
    registration = {"provider": "vllm", "base_url": "https://one.invalid", "model": "model"}
    backend = SimpleNamespace(_endpoint_routes={"one": registration})
    pin = OwnerEndpointPin(lambda: ("vllm", backend, "endpoint:one"), lambda: None)

    async def provider(**args):
        args["harness_pre_send"]()
        registration["base_url"] = "https://other.invalid"
        raise httpx.ConnectTimeout("private")

    with pytest.raises(EndpointBindingChanged), pin.inference(ContextBudget(8192)):
        args = dict(ARGS)
        prepare_backend_call("vllm", backend, args)
        await native_runtime.run_assignment("vllm", "cli", provider, args)
    assert starts == [0]


def test_recovery_projection_drops_unrecognized_or_untrusted_fields():
    row = {"guardian_recovery": {
        "tool": "device.health", "cause": "session_unavailable", "outcome": "completed", "prompt": "private",
    }}
    assert project_task_metadata(row) == {}
    row["guardian_recovery"]["tool"] = "replace_worker"
    assert project_task_metadata(row) == {"guardian_recovery": {
        "tool": "replace_worker", "cause": "session_unavailable", "outcome": "completed",
    }}


def test_grouped_mcp_transport_error_is_recoverable_only_for_matching_leaves():
    from anyio import ClosedResourceError
    from policies.guardian_recovery import recovery_plan

    interrupted = ExceptionGroup("outer", [
        ClosedResourceError(), ExceptionGroup("inner", [NativeTransportError("ack")]),
    ])
    assert recovery_plan("native_session", interrupted, has_response=True) == {
        "cause": "delivery_interrupted", "tool": "redeliver_response",
    }
    assert recovery_plan("native_session", interrupted)["tool"] == "replace_worker"
    assert recovery_plan("inference", interrupted) is None
    mixed = ExceptionGroup("mixed", [interrupted, ValueError("invalid owner argument")])
    assert recovery_plan("native_session", mixed, has_response=True) is None
