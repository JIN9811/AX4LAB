"""Guardian recovery should preserve work, warnings and active interlocks."""
from unittest.mock import AsyncMock

import pytest

from agents.base_agent import AgentResult
from agents.core.guardian.agent import GuardianAgent
from orchestrator.state import Mode, Stage
from tests.unit.test_guardian_agent import _CtxStub, _state, _valid_spec
from tests.unit.test_langgraph_runtime import _retry_test_loop
from tests.unit.test_runtime_recovery_and_manipulation_status import ResultAgent, runtime_fixture


@pytest.mark.asyncio
async def test_advisory_failure_cannot_turn_into_equipment_failure():
    ctx = _CtxStub()
    ctx.complete = AsyncMock(side_effect=TimeoutError("model unavailable"))
    result = await GuardianAgent().run(_state(mode=Mode.LIVE), ctx)
    assert result.data["guardian"]["decision"] == "continue"
    assert "TimeoutError" in result.data["guardian"]["policy_note"]


@pytest.mark.asyncio
async def test_advice_does_not_override_device_failure():
    ctx = _CtxStub(health={"robot": "fault"})
    ctx.complete = AsyncMock(side_effect=TimeoutError())
    result = await GuardianAgent().run(_state(mode=Mode.LIVE), ctx)
    assert result.data["guardian"]["action"] == "safe_stop"


@pytest.mark.asyncio
async def test_uncertainty_alone_does_not_pause_or_repeat_an_experiment(tmp_path):
    result = await GuardianAgent().run(_state(uncertainty=0.6), _CtxStub())
    assert result.data["guardian"]["action"] == "retry"
    loop, state, _ = runtime_fixture(tmp_path, agent=ResultAgent("guardian_agent", result.data))
    await loop.step()
    assert not state.is_paused and state.stage == Stage.DESIGN and state.loop_count == 1


def test_no_implicit_design_limits():
    spec = {**_valid_spec(), "constraints": {}, "specimen_size_mm": [50]*3,
            "expected_mass_g": 75, "wall_thickness_mm": 0.35, "cell_size_mm": 1}
    assert GuardianAgent()._validate_design_spec(spec, [])["status"] == "pass"
    spec["constraints"] = {"max_mass_g": 60}
    assert GuardianAgent()._validate_design_spec(spec, [])["status"] == "fail"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [Mode.TEST, Mode.LIVE])
async def test_unavailable_reviewer_retries_only_failed_calculation(tmp_path, mode):
    loop, state, owner, events = _retry_test_loop(
        tmp_path, module_retry={"max_attempts": 2, "backoff_s": 0}, global_max_retry=2)
    state.mode = mode
    state.current_experiment_spec = _valid_spec()
    loop._review_failure = AsyncMock(return_value={"status": "unavailable"})
    owner.run = AsyncMock(side_effect=[
        AgentResult(success=False, summary="unavailable", data={"experiment_spec": _valid_spec(), "warnings": ["slow model"]}),
        AgentResult(success=False, summary="retry", data={"experiment_spec": _valid_spec()}),
        AgentResult(success=True, summary="calculated", data={"experiment_spec": _valid_spec()}),
    ])
    for _ in range(2):
        await loop.step()
        assert state.stage == Stage.DESIGN and not state.is_paused
    await loop.step()
    assert state.stage == Stage.SPECIMEN and state.loop_count == 0
    assert owner.run.await_count == 3
    assert GuardianAgent._resolve_graph_gate_pressure(state)["active_gate_count"] == 0
    assert len([evt for evt in events if evt["event_type"] == "retry"]) == 2


@pytest.mark.asyncio
async def test_decision_retries_and_closes_review_on_success(tmp_path):
    from agents.core.orchestrator.error_recovery import review
    from tests.unit.test_error_review import mock

    loop, state, owner, events = _retry_test_loop(
        tmp_path, module_retry={"max_attempts": 1, "backoff_s": 0}, global_max_retry=1)
    state.mode = Mode.LIVE
    state.current_experiment_spec = _valid_spec()
    ctx = mock("retry_owner")

    async def route(gate, *, retry=False, **kwargs):
        return await review(ctx, state, gate, retry_allowed=retry)

    loop._review_failure = route
    owner.run = AsyncMock(side_effect=[
        AgentResult(success=False, summary="unavailable", data={"experiment_spec": _valid_spec()}),
        AgentResult(success=True, summary="done", data={"experiment_spec": _valid_spec(),
                    "retry_history": [{"status": "failed"}], "warnings": [{"ok": False}]}),
    ])
    await loop.step()
    ctx.complete.assert_awaited_once()
    assert state.run_metadata["latest_error_review"]["status"] == "retrying"
    from agents.core.orchestrator.error_recovery import retry_feedback
    assert retry_feedback(state, Stage.DESIGN)["diagnosis"] == "check"
    assert retry_feedback(state, Stage.ANALYSIS) is None
    await loop.step()
    assert state.stage == Stage.SPECIMEN and not state.is_paused
    assert state.run_metadata["latest_error_review"]["status"] == "resolved"
    assert GuardianAgent._resolve_graph_gate_pressure(state)["active_gate_count"] == 0
    assert any(e["event_type"] == "retry" and e["payload"]["retry_source"] == "orchestrator" for e in events)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [ConnectionResetError(), {"status": "failed", "review_transient": True}])
async def test_transient_review_resumes_saved_handoff_without_new_work(failure):
    from types import SimpleNamespace
    from orchestrator.handoff_boundary import review_handoff
    from tests.unit.test_scoped_execution_reliability import state

    def response(decision):
        return SimpleNamespace(data={"orchestration_decision": decision})

    review = AsyncMock(side_effect=[response(failure) if isinstance(failure, dict) else failure,
                                    response({"status": "prepared"})])
    args = dict(state=state(), ctx=None, registry=SimpleNamespace(get=lambda name: SimpleNamespace(run=review)),
                catalog=SimpleNamespace(describe=lambda *args: []), key="saved", candidate="guardian",
                payload={"result": {"completed": True}}, settings={})
    for _ in range(2):
        assert (await review_handoff(**args))["status"] == "prepared"
    assert review.await_count == 2


@pytest.mark.parametrize("stage", [Stage.DESIGN, Stage.ANALYSIS])
def test_recover_real_decision_envelope_without_replaying_hardware(stage):
    from agents.analysis.agent import AnalysisAgent
    from agents.core.orchestrator.error_recovery import retryable
    from policies.guardian_gate import guardian_gate
    from policies.guardian_gate_lifecycle import new_agent_attempt
    from tests.unit.test_error_review import setup

    state, _ = setup()
    state.stage = stage
    state.run_metadata.clear()
    if stage == Stage.DESIGN:
        decision = {"status": "failed", "failure_code": "DESIGN_DECISION_TIMEOUT"}
        payload = {"failure_code": decision["failure_code"], "design_decision": decision,
                   "design_report": {"status": "failed", "design_decision": decision,
                                     "handoff_to_specimen": {"status": "blocked"}}}
    else:
        payload = AnalysisAgent()._blocked_result(state=state, summary="Analysis decision invalid",
            analysis={"ok": False, "failure_code": "ANALYSIS_DECISION_INVALID", "decisions": []},
            metrics={}, source_meta={}, equipment_result={}).data
        payload.setdefault("failure_code", "AGENT_RESULT_FAILED")
    gate = guardian_gate(state=state, stage=stage.value, phase="post", agent=stage.value + "_agent", payload=payload)
    gate["audit_log"]["agent_attempt"] = new_agent_attempt(state, "a")
    assert retryable(state, gate, payload)
    gate["alarms"].append({"source_path": "payload.device", "reason_code": "HEARTBEAT_LOST", "severity": "blocking"})
    assert not retryable(state, gate, payload)


def test_completed_software_receipt_does_not_block_retry():
    from agents.core.orchestrator.error_recovery import retryable
    from tests.unit.test_error_review import setup

    state, gate = setup()
    call = dict(stage="analysis", loop_id=0, call_id="a", tool="analysis.read", status="requested")
    records = state.run_metadata["tool_call_records"] = [call, dict(call, status="completed", call_id="b")]
    assert not retryable(state, gate, {})
    records.append(dict(call, status="completed"))
    assert retryable(state, gate, {})
    records.extend([dict(call, tool="robot.pick_place"), dict(call, tool="robot.pick_place", status="completed")])
    assert not retryable(state, gate, {})


@pytest.mark.asyncio
async def test_guardian_can_recover_its_own_failed_invocation_in_one_gui_step(tmp_path):
    from types import SimpleNamespace
    from app.control.contracts import step_with_scheduled_retries
    from tests.unit.test_experiment_progress import campaign, guardian_runtime

    state = campaign()
    runtime, calls = guardian_runtime(state, tmp_path)
    guardian = runtime._agent_registry.get("guardian_agent")
    original = guardian.run

    async def fail_once(*args):
        guardian.run = original
        raise ConnectionError("interrupted review")

    guardian.run = fail_once
    await step_with_scheduled_retries(SimpleNamespace(_state=state), runtime)
    assert state.stage == Stage.COMPLETE and state.loop_count == 1
    assert not state.is_paused and calls.count("guardian_reasoning") == 1
    failed = next(gate for gate in state.run_metadata["guardian_gates"] if gate["phase"] == "exception")
    assert failed["audit_log"]["lifecycle"] == "resolved"
