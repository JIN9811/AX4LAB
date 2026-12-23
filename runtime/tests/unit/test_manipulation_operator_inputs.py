"""Run the owner against in-memory settings and no callable hardware."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agents.manipulation import agent as owner
from agents.manipulation import saved_task
from orchestrator.state import Mode, OrchestratorState, Stage
from utils.manipulation_profile import normalize_manipulation_agent_profile


@pytest.fixture
def setup(monkeypatch):
    profile = normalize_manipulation_agent_profile({
        "policy_path": "/offline/configured-policy", "rollout_action_clamp": True,
    })
    monkeypatch.setattr(owner, "load_manipulation_agent_profile", lambda: profile)
    return OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE,
                             stage=Stage.MANIPULATION, loop_count=2,
                             current_experiment_spec={"specimen_id": "current", "task_id": "transfer_to_utm"},
                             run_metadata={"specimen_result": {"ok": True, "specimen_id": "current"}})


@pytest.mark.parametrize("prior", [{"run_id": "old"}, {"experiment_id": "other"},
                                    {"specimen_id": "previous"}, {"loop_id": 1}])
def test_old_equipment_result_cannot_select_disposal_for_this_transfer(setup, prior):
    setup.run_metadata["equipment_result"] = dict(status="completed", **prior)
    agent = owner.ManipulationAgent()
    assert agent._task_id(setup, {}) == "transfer_to_utm"
    assert agent._lerobot_payload(setup, "", "lerobot_policy")["task_id"] == "transfer_to_utm"


def test_this_cycle_still_selects_disposal(setup):
    setup.run_metadata["equipment_result"] = dict(status="completed", run_id="run", experiment_id="exp",
                                                  specimen_id="current", loop_id=2)
    assert owner.ManipulationAgent()._lerobot_payload(setup, "", "lerobot_policy")["task_id"] == "clear_utm_to_disposal"


@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.asyncio
async def test_plan_only_does_not_need_live_consent_or_claim_movement(setup, pinned):
    spec = setup.current_experiment_spec
    if pinned:
        spec["mtc_task"] = dict(task_id="pinned", revision=1, mode="planning", target="physical")
    spec.update(execution_policy={"manipulation": "preflight_only"}, confirm_live_execute=False)
    tools = SimpleNamespace(list_tools=lambda: [], call=Mock(side_effect=AssertionError("no actuation")))
    ctx = SimpleNamespace(tools=tools)
    agent = owner.ManipulationAgent()
    result = await agent._run_task(setup, ctx)
    assert result.success
    plan = result.data["manipulation_preflight"]
    assert plan["actuation_performed"] is plan["preflight"]["operator_confirmed"] is False
    packet = result.data["robot_task_result"]
    assert packet["status"] == "pending" and packet["completion_status"] == "preflight_complete"
    assert packet["stage_machine"]["completed_stages"] == ["preflight"]
    assert not packet["stage_machine"]["blocked_stage"]
    screen = result.data["manipulation_agent_report"]
    assert screen["status"] == "execution_ready_pending_approval"
    assert screen["actuation_performed"] is False
    assert not screen.get("motion_trajectory", {}).get("series")
    assert not screen.get("performance_kpis", {}).get("manipulation_success_pct")
    assert result.data["manipulation"]["verification_status"]["status"] == "not_started"
    spec.pop("execution_policy")
    assert not (await agent._run_task(setup, ctx)).success
    tools.call.assert_not_called()


def test_saved_task_uses_configured_instruction(setup):
    setup.current_experiment_spec["task_instruction"] = "이 시편을 옮겨 주세요"
    task = dict(task_id="pinned", revision=1, target="physical", mode="planning")
    payload = saved_task.payload_for(setup, task, {}, {})
    assert payload["task_instruction"] == setup.current_experiment_spec["task_instruction"]
    assert payload["mtc_task"] == task


def test_valid_zero_operator_weights_survive_test_aliases(setup):
    setup.mode = Mode.TEST
    setup.current_experiment_spec.update(lerobot_rollout_temporal_ensemble_coeff=0.0,
                                         lerobot_rollout_rtc_max_guidance_weight=0.0)
    payload = owner.ManipulationAgent()._lerobot_payload(setup, "", "lerobot_policy")
    assert payload["rollout_temporal_ensemble_coeff"] == 0.0
    assert payload["rollout_rtc_max_guidance_weight"] == 0.0


@pytest.mark.parametrize("key", ["task_id", "manipulation_task_id", "skill_id", "robot_task_id"])
def test_unscoped_old_record_cannot_replace_explicit_transfer(setup, key):
    setup.run_metadata["equipment_result"] = {"status": "completed"}
    setup.current_experiment_spec.pop("task_id")
    setup.current_experiment_spec[key] = "transfer_to_utm"
    agent = owner.ManipulationAgent()
    assert agent._lerobot_payload(setup, "", "lerobot_policy")["task_id"] == "transfer_to_utm"
    setup.run_metadata["utm_clear_execution"] = dict(run_id="run", specimen_id="current", loop_id=2)
    assert agent._lerobot_payload(setup, "", "lerobot_policy")["task_id"] == "clear_utm_to_disposal"


def test_preflight_flags_describe_a_plan_before_consent(setup):
    setup.current_experiment_spec.update(execution_policy={"manipulation": "preflight_only"})
    payload = owner.ManipulationAgent()._lerobot_payload(setup, "", "lerobot_policy")
    assert payload["dry_run"] is True and payload["confirm_live_execute"] is False


def test_sparse_specimen_history_does_not_break_task_lookup(setup):
    setup.current_experiment_spec.pop("specimen_id")
    setup.run_metadata.update(equipment_result={"status": "complete", "run_id": "old"}, specimen_result="old")
    assert owner.ManipulationAgent()._task_id(setup, {}) == "transfer_to_utm"


@pytest.mark.asyncio
async def test_running_saved_task_uses_status_only_without_fresh_pickup(setup, monkeypatch):
    from unittest.mock import AsyncMock
    task = dict(task_id="pinned", revision=1, mode="planning", target="physical")
    setup.current_experiment_spec.update(mtc_task=task, dry_run=False, confirm_live_execute=True)
    agent = owner.ManipulationAgent()
    payload = agent._lerobot_payload(setup, "", "saved_mtc")
    job = "c" * 32
    record = setup.run_metadata["mtc_execution"] = dict(payload, robot_run_id=job, status="RUNNING")
    monkeypatch.setattr(agent, "_report_task", AsyncMock(return_value="reported"))
    tools = SimpleNamespace(call=Mock(return_value=dict(ok=True, status="SUCCEEDED", robot_run_id=job)))
    assert await agent._run_task(setup, SimpleNamespace(tools=tools)) == "reported"
    assert tools.call.call_count == 1 and tools.call.call_args.args[0] == "lerobot.manipulation.status"
    assert tools.call.call_args.args[1]["robot_run_id"] == job
    assert record["status"] == "SUCCEEDED"
