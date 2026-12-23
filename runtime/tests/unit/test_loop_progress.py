"""Exercise loop progress without sending device requests."""
from types import SimpleNamespace

import pytest

from agents.core.guardian.agent import GuardianAgent
from app.bootstrap import load_runtime
from orchestrator.handoff_projection import project_handoff_prompt
from orchestrator.state import Mode, OrchestratorState, Stage
from policies.guardian_gate import guardian_gate
from tests.integration.test_orchestrator_handoff_projection import packet


def state(stage):
    return OrchestratorState(run_id="current", experiment_id="active", mode=Mode.TEST, stage=stage)


@pytest.mark.parametrize("stage", [
    Stage.DESIGN, Stage.SPECIMEN, Stage.VISION, Stage.MANIPULATION, Stage.EQUIPMENT,
    Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO, Stage.GUARDIAN,
])
def test_warning_and_history_cannot_issue_new_commands(stage):
    payload = {
        "history": [{"status": "failed", "safe_stop_recommended": True}],
        "retry_history": [{"requires_approval": True}],
        "warnings": ["STOPWATCH_LATE", "APPROVAL_GRANTED", "NO_APPROVAL_REQUIRED", "NO_STOP_REQUESTED", "Optional observer stopped",
                     {"failure_code": "OPTIONAL_SENSOR_UNAVAILABLE"}],
        "issues": [{"code": "CACHE_MISS", "severity": "warning"},
                   {"failure_code": "OPTIONAL_LOG_FAILED", "blocking": False}],
    }
    result = guardian_gate(state=state(stage), stage=stage.value, phase="post", payload=payload)
    assert result["decision"] == "allow_with_warning"
    assert all(a["severity"] == "warning" for a in result["alarms"])


@pytest.mark.parametrize("current,decision", [
    ({"failure_code": "EMERGENCY_STOP"}, "safe_stop"),
    ({"requires_human_approval": True}, "require_human_approval"),
    ({"warnings": [{"failure_code": "MOTOR_FAULT", "severity": "critical"}]}, "safe_stop"),
    ({"warnings": [{"blocks_workflow": True}]}, "block"),
    ({"warnings": [{"failure_code": "MOTOR_FAULT", "blocking": True}]}, "block"),
])
def test_current_signals_still_apply(current, decision):
    result = guardian_gate(state=state(Stage.MANIPULATION), stage="manipulation", phase="post", payload=current)
    assert result["decision"] == decision


def test_pressure_only_includes_this_experiment():
    live = state(Stage.GUARDIAN)
    live.run_metadata["guardian_gates"] = [
        {"decision": "safe_stop", "run_id": "older"},
        {"decision": "block", "experiment_id": "other"},
        {"decision": "block", "run_id": live.run_id, "gate_id": "active"},
    ]
    pressure = GuardianAgent._resolve_graph_gate_pressure(live)
    assert [row["gate_id"] for row in pressure["active_gates"]] == ["active"]


def test_handoff_fits_repeated_inspection_without_changing_evidence():
    envelope = packet()
    envelope["trace"] = [{"choice": {"reason": str(i) * 800}, "result": {}} for i in range(60)]
    view = project_handoff_prompt(envelope)
    assert view["trace"][-1]["choice"] == envelope["trace"][-1]["choice"]
    assert view["presentation"]["earlier_inspections"]["retained_server_side"]
    assert view["evidence"] == project_handoff_prompt(packet())["evidence"]
    assert len(envelope["trace"]) == 60


@pytest.mark.asyncio
async def test_tail_handles_many_steps_until_graph_finishes(monkeypatch):
    controller = load_runtime()
    controller._state.mode = Mode.TEST
    steps = 0

    async def step():
        nonlocal steps
        steps += 1
        controller._state.stage = (Stage.COMPLETE if steps == 100 else
                                   Stage.BO if steps % 2 else Stage.ANALYSIS)

    monkeypatch.setattr(controller, "_new_execution_run_loop", lambda **kw: SimpleNamespace(step=step))
    result = await controller._run_planning_loop_tail({}, resume_stage=Stage.ANALYSIS)
    assert steps == 100
    assert result["ok"] and controller._state.stage == Stage.COMPLETE


def test_review_from_a_different_experiment_is_not_a_new_pause():
    from policies.guardian_condition import guardian_review_hold

    live = state(Stage.ANALYSIS)
    review = {"source": "guardian_gate", "status": "pending", "experiment_id": "old"}
    live.run_metadata["runtime_approvals"] = {"a": review}
    assert guardian_review_hold(live) is None
    review["experiment_id"] = live.experiment_id
    assert guardian_review_hold(live) is review


@pytest.mark.parametrize("new_run,session", [("new", "arm1"), ("same", "arm2")])
def test_utm_retries_do_not_inherit_an_expired_camera_deadline(new_run, session):
    from datetime import datetime, timedelta, timezone
    from utils.vision_operator_intervention import active_intervention, begin_intervention

    now = datetime.now(timezone.utc)
    metadata = {}
    args = dict(checkpoint="utm_post_place", capture={}, automatic_recovery=True)
    begin_intervention(metadata, run_id="same", now=now, rollout_session_id="arm1", **args)
    assert not active_intervention(metadata, run_id="unrelated")
    later = now + timedelta(seconds=301)
    current = begin_intervention(metadata, run_id=new_run, now=later, rollout_session_id=session, **args)
    assert current["retry_started_at"] == later.isoformat()
    assert current["retry_count"] == 0
    assert current["rollout_session_id"] == session


@pytest.mark.asyncio
@pytest.mark.parametrize("old_key", ["analysis:loop-0:analysis", "analysis:loop-0:other"])
async def test_prior_module_rejection_does_not_lock_new_run(old_key):
    from orchestrator.stage_admission import StageAdmission

    runtime = StageAdmission()
    runtime._state = state(Stage.ANALYSIS)
    runtime._state.run_metadata["runtime_approvals"] = {old_key: {
        "source": "module_gate", "status": "rejected",
        "binding": {"run_id": "previous", "stage": "analysis", "loop": 0},
    }}
    assert await runtime._module_approval_ready(
        stage=Stage.ANALYSIS, agent_name="analysis_agent", module_runtime={}, status=SimpleNamespace())


def test_unobserved_placeholder_is_not_a_failure_or_a_health_reading():
    live = state(Stage.GUARDIAN)
    live.device_health["camera"] = "unknown"
    response = {"ok": True, "robot": "ready", "observed_devices": ["robot"]}
    ctx = SimpleNamespace(tools=SimpleNamespace(call=lambda *_: response))
    health = GuardianAgent()._resolve_device_health(live, ctx)
    assert health["snapshot"]["camera"] == "unknown" and not health["unhealthy_devices"]
    assert live.run_metadata["guardian_health_observation"]["devices"] == ["robot"]
    response.update(camera="offline", observed_devices=["camera", "robot"])
    assert GuardianAgent()._resolve_device_health(live, ctx)["status"] == "fail"
