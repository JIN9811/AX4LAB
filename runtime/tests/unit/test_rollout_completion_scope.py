"""Check recovery from mixed snapshots without a live rollout or camera."""
from types import SimpleNamespace

import pytest

from agents.manipulation.agent import ManipulationAgent
from tests.unit.test_manipulation_lerobot_agent import _isolate_manipulation_profile, _post_specimen_completion_state


@pytest.fixture
def recovery(tmp_path, monkeypatch, handoff_no_external):
    _isolate_manipulation_profile(tmp_path, monkeypatch)
    state = _post_specimen_completion_state()
    state.loop_count = 2
    state.current_experiment_spec["lerobot_profile_id"] = "fake_omx_ai"
    previous = state.run_metadata["manipulation_result"]
    packet = state.run_metadata["robot_task_result"]
    scope = dict(run_id=state.run_id, experiment_id=state.experiment_id,
                 specimen_id=state.run_metadata["specimen_result"]["specimen_id"])
    previous.update(scope, loop_id=2)
    packet.update(scope, loop_id="loop-2")
    calls = []

    def call(name, payload):
        calls.append((name, payload["session_id"], payload["profile_id"]))
        assert name == "lerobot.rollout.status"
        return dict(ok=True, tool=name, workflow="rollout", session_id=payload["session_id"],
                    status="RUNNING", action_count=0, runtime_phase="PROCESS_STARTED")

    tools = SimpleNamespace(list_tools=lambda: ["lerobot.rollout." + n for n in ("status", "stop", "start")],
                            call=call)
    return state, SimpleNamespace(tools=tools), calls


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [
    {"run_id": "old"}, {"experiment_id": "other"}, {"specimen_id": "old"},
    {"loop_id": "loop-1"}, {"transfer_task": {"specimen_id": "old"}},
    {"execution_policy_mode": "preflight_only", "actuation_performed": False,
     "status": "execution_ready_pending_approval"},
])
async def test_current_handoff_does_not_inherit_previous_session_or_profile(recovery, stale):
    state, ctx, calls = recovery
    previous = state.run_metadata["manipulation_result"]
    previous.update(stale, session_id="old-session", profile_id="old-profile", error="old error")
    current = state.run_metadata["robot_task_result"]["rollout_session_id"]
    result = await ManipulationAgent()._run_task(state, ctx)
    assert calls == [("lerobot.rollout.status", current, "fake_omx_ai")]
    assert "error" not in result.data["manipulation"]
    assert result.data["manipulation"]["completion_status"] != "verified_complete"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["POLICY_ACTIVE", "UNKNOWN", "STARTING"])
async def test_current_session_is_polled_even_if_the_handoff_is_old(recovery, status):
    state, ctx, calls = recovery
    state.latest_observations.pop("vision_manipulation_completion")
    state.run_metadata["robot_task_result"].update(rollout_session_id="old", loop_id=1)
    previous = state.run_metadata["manipulation_result"]
    previous.update(status=status)
    await ManipulationAgent()._run_task(state, ctx)
    assert calls == [("lerobot.rollout.status", previous["session_id"], "fake_omx_ai")]


@pytest.mark.asyncio
async def test_conflicting_current_sessions_do_not_start_or_stop_anything(recovery):
    state, ctx, calls = recovery
    state.run_metadata["robot_task_result"]["rollout_session_id"] = "conflicting"
    with pytest.raises(ValueError, match="rollout session"):
        await ManipulationAgent()._run_task(state, ctx)
    assert not calls


@pytest.mark.parametrize("change", ["preflight", "old"])
def test_historical_or_plan_only_reports_do_not_supply_a_session(recovery, change):
    state, _, _ = recovery
    if change == "old":
        state.run_metadata["manipulation_result"]["loop_id"] = 1
        state.run_metadata["robot_task_result"]["loop_id"] = "loop-1"
    else:
        state.run_metadata["manipulation_result"].update(execution_policy_mode="preflight_only",
            actuation_performed=False, status="execution_ready_pending_approval")
        state.run_metadata["robot_task_result"].update(completion_status="preflight_complete")
    agent = ManipulationAgent()
    payload = agent._lerobot_payload(state, "", "lerobot_policy")
    assert agent._existing_rollout_response_for_completion(
        state=state, payload=payload, task_id="transfer_to_utm", strategy="lerobot_policy",
        vision_context=agent._vision_context(state, {"fresh": True})) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", ["manipulation_result", "robot_task_result"])
async def test_same_session_name_cannot_displace_a_scoped_current_record(recovery, stale):
    state, ctx, calls = recovery
    row = state.run_metadata[stale]
    row.update(loop_id="loop-1", profile_id="old-profile")
    current = state.latest_observations["vision_manipulation_completion"]["session_id"]
    await ManipulationAgent()._run_task(state, ctx)
    assert calls == [("lerobot.rollout.status", current, "fake_omx_ai")]


@pytest.mark.asyncio
async def test_unscoped_legacy_response_does_not_override_current_handoff(recovery):
    state, ctx, calls = recovery
    state.run_metadata["manipulation_result"] = dict(session_id="legacy", status="POLICY_ACTIVE")
    current = state.run_metadata["robot_task_result"]["rollout_session_id"]
    await ManipulationAgent()._run_task(state, ctx)
    assert calls == [("lerobot.rollout.status", current, "fake_omx_ai")]


@pytest.mark.asyncio
async def test_unresolved_without_session_cannot_restart(recovery):
    state, ctx, calls = recovery
    state.latest_observations.pop("vision_manipulation_completion")
    state.run_metadata.pop("robot_task_result")
    state.run_metadata["manipulation_result"].update(status="UNKNOWN", session_id="")
    with pytest.raises(ValueError, match="rollout session"):
        await ManipulationAgent()._run_task(state, ctx)
    assert not calls


@pytest.mark.asyncio
async def test_awaiting_handoff_without_completion_uses_only_current_session(recovery):
    state, ctx, calls = recovery
    state.latest_observations.pop("vision_manipulation_completion")
    state.run_metadata["manipulation_result"].update(session_id="stale", loop_id="loop-1")
    current = state.run_metadata["robot_task_result"]["rollout_session_id"]
    await ManipulationAgent()._run_task(state, ctx)
    assert calls == [("lerobot.rollout.status", current, "fake_omx_ai")]


@pytest.mark.asyncio
async def test_conflicting_partial_scope_never_falls_through_to_start(recovery):
    state, ctx, calls = recovery
    state.run_metadata["manipulation_result"].pop("loop_id")
    state.run_metadata["robot_task_result"]["loop_id"] = 1
    with pytest.raises(ValueError, match="rollout session"):
        await ManipulationAgent()._run_task(state, ctx)
    assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["missing", "disagreement", "wrong_session"])
async def test_public_agent_reports_status_conflict_without_stopping_or_resubmitting(recovery, error):
    state, ctx, calls = recovery
    session = state.run_metadata["manipulation_result"]["session_id"]
    if error == "missing":
        state.latest_observations.clear()
        state.run_metadata.pop("robot_task_result")
        state.run_metadata["manipulation_result"].update(status="UNKNOWN", session_id="")
    elif error == "disagreement":
        state.run_metadata["robot_task_result"]["rollout_session_id"] = "other"
    else:
        def mismatch(name, payload):
            calls.append((name, payload["session_id"]))
            return dict(ok=True, status="RUNNING", session_id="other", runtime_phase="ACTION_ACTIVE", action_count=10)
        ctx.tools.call = mismatch
    result = await ManipulationAgent().run(state, ctx)
    assert not result.success
    assert result.data["failure_code"] == ("ROLLOUT_STATUS_SESSION_MISSING" if error == "missing"
                                           else "ROLLOUT_STATUS_SESSION_MISMATCH")
    assert calls == ([("lerobot.rollout.status", session)] if error == "wrong_session" else [])
