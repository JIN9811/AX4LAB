"""Execution, saved handoffs and the operator view must agree on campaign completion."""
from types import SimpleNamespace

import pytest

from agents.core.guardian.agent import GuardianAgent
from agents.core.orchestrator.agent import OrchestratorAgent
from agents.registry import AgentRegistry
from knowledge.failure_memory import FailureMemory
from logging_system.structured_logger import StructuredLogger
from mcp_tools.tool_registry import ToolRegistry
from orchestrator.langgraph_runtime import LangGraphRunLoop
from orchestrator.state import OrchestratorState, Stage, Mode
from orchestrator.supervisor import (
    build_orchestration_plan, build_orchestrator_control_plane_snapshot,
    build_orchestrator_followup, build_orchestrator_handoff_packet,
)
from tests.unit.test_guardian_agent import _valid_spec, _CtxStub


def campaign(*, cycle=1, total=1, mode=Mode.LIVE):
    state = OrchestratorState(run_id='campaign', experiment_id='exp', mode=mode, stage=Stage.GUARDIAN,
                              loop_count=cycle - 1, current_experiment_spec=_valid_spec())
    state.run_metadata['planning_cycle_contract'] = dict(
        schema='planning_cycle_contract.v1', mode=mode.value, total_cycles=total, source='planning_runtime')
    return state


def guardian_runtime(state, tmp_path):
    registry = AgentRegistry()
    registry.register(GuardianAgent())
    registry.register(OrchestratorAgent())
    tools = ToolRegistry()
    tools.register("device.health", lambda _: {"ok": True, "printer": "ready"})
    calls = []

    async def complete(task, prompt, **kwargs):
        calls.append(task)
        return SimpleNamespace(text="Checks clear", model="controlled")

    ctx = SimpleNamespace(complete=complete, tools=tools, failure_memory=FailureMemory())
    loop = LangGraphRunLoop(state=state, agent_registry=registry, orchestrator_agent_name="orchestrator_agent",
        ctx=ctx, logger=StructuredLogger(tmp_path / "events.jsonl", tmp_path / "summary.log"))
    return loop, calls


@pytest.mark.parametrize('total', [1, 3])
async def test_last_live_review_never_schedules_or_asks_for_design(tmp_path, total):
    state = campaign(cycle=total, total=total)
    runtime, calls = guardian_runtime(state, tmp_path)
    await runtime.step()
    meta = state.run_metadata
    assert state.stage == Stage.COMPLETE and state.loop_count == total
    assert calls == ["guardian_reasoning"]
    assert not meta.get("orchestrator_pending_handoff")
    assert not meta.get("orchestrator_incoming_handoff")
    assert meta["latest_orchestrator_decision"]["selected"] == "complete"
    assert meta["latest_orchestrator_handoff"]["to_stage"] == "complete"
    assert meta["latest_orchestration_plan"]["next_recommended_stage"] == "complete"
    assert meta["latest_orchestrator_control_plane"]["task_queue"]["items"] == []


@pytest.mark.parametrize("stage", [Stage.COMPLETE, Stage.ERROR])
def test_inactive_run_must_not_show_new_work_or_require_new_inputs(stage):
    s = campaign()
    s.stage = stage
    s.loop_count = 1
    plan = build_orchestration_plan(state=s)
    assert plan['route'] == []
    assert plan['next_recommended_stage'] == stage.value
    assert plan['serial_physical_actions'] == []
    view = build_orchestrator_control_plane_snapshot(state=s, orchestration_plan=plan)
    assert view['task_queue']['items'] == []
    assert view['next_action']['next_agent'] == ''
    assert view['next_action']['status'] == stage.value
    assert view['missing_inputs']['missing_count'] == 0


async def test_approved_campaign_longer_than_workspace_default_continues():
    s = campaign(cycle=15, total=20, mode=Mode.TEST)
    result = await GuardianAgent().run(s, _CtxStub())
    assert result.data['guardian']['decision'] == 'continue'


async def test_explicit_last_cycle_keeps_unresolved_review_before_completion(tmp_path):
    s = campaign()
    s.latest_observations["anomaly"] = True
    runtime, calls = guardian_runtime(s, tmp_path)
    await runtime.step()
    assert s.stage == Stage.GUARDIAN and s.is_paused
    assert s.loop_count == 0 and s.run_metadata['guardian_recovery_wait']['status'] == 'waiting'


def test_final_and_intermediate_bo_deliverables_are_distinct():
    s = campaign(cycle=2, total=2)
    s.stage = Stage.BO
    plan = build_orchestration_plan(state=s)
    step = plan["route"][0]
    packet = build_orchestrator_handoff_packet(state=s, from_stage=Stage.KNOWLEDGE, to_stage=Stage.BO)
    assert "next_design_request" not in step["required_outputs"]
    assert "bo_result" in step["required_outputs"]
    assert packet["required_outputs"] == step["required_outputs"]
    s.loop_count = 0
    assert "next_design_request" in build_orchestration_plan(state=s)["route"][0]["required_outputs"]


def test_final_bo_does_not_announce_new_candidate():
    s = campaign()
    followup = build_orchestrator_followup(state=s, stage=Stage.BO, trigger='post_stage',
        next_stage=Stage.GUARDIAN, payload={"bo_result": {"ok": True, "optimization_phase": "final_report",
            "decision": {"status": "completed", "decision": "final_report"}, "recommendation": {}}})
    assert "next candidate" not in followup["opinion"]
    assert "Design" not in followup["recommendation"]
    assert followup["next_agent"] == "guardian_agent"
