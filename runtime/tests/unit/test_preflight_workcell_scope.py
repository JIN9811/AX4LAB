"""A non-actuating Test plan must not reserve the real UTM or robot."""
from types import SimpleNamespace

import pytest

from orchestrator.state import Mode
from orchestrator.step_receipt import _physical


def _state():
    return SimpleNamespace(
        mode=Mode.TEST, run_id="preflight", loop_count=1,
        current_experiment_spec={
            "specimen_id": "sample",
            "execution_policy": {role: "preflight_only" for role in
                                 ("printer", "manipulation", "lab_equipment")},
            "printer_test_path": "physical_print", "test_printer_transport": "real",
            "allow_test_equipment_live": True,
        },
        run_metadata={"specimen_result": {"printer_path": "installed_printer", "physical_intent": True}},
    )


@pytest.mark.parametrize("stage", ["manipulation", "equipment"])
def test_non_actuating_plan_never_reserves_the_workcell_even_for_installed_printer(stage):
    state = _state()
    assert not _physical(state, stage)


@pytest.mark.parametrize("stage", ["manipulation", "equipment"])
@pytest.mark.parametrize("change", ["unspecified", "execute", "clearance"])
def test_actuating_partial_or_recovery_plan_keeps_its_workcell_reservation(stage, change):
    state = _state()
    role = "lab_equipment" if stage == "equipment" else stage
    policy = state.current_experiment_spec["execution_policy"]
    if change == "clearance":
        state.run_metadata["utm_clear_execution"] = {
            "run_id": "preflight", "loop_id": 1, "specimen_id": "sample",
        }
    elif change == "unspecified":
        policy.pop(role)
    else:
        policy[role] = change
    assert _physical(state, stage)


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", [True, False])
async def test_tail_distinguishes_guardian_stop_from_cycle_completion(monkeypatch, blocked):
    from app.bootstrap import load_runtime
    from orchestrator.state import Stage

    controller = load_runtime()
    state = controller._state
    state.mode = Mode.TEST
    gate = dict(schema="guardian_gate_result.v1", run_id=state.run_id, loop_id=state.loop_count,
                stage="vision", phase="post", gate_id="guard-1", status="blocked",
                decision="safe_stop", ok_for_next_stage=False, reason_code="SYSTEM_SAFE_STOP_RECOMMENDED")
    if not blocked:
        # A gate from a previous attempt must not override a new terminal event.
        state.run_metadata["latest_guardian_gate"] = gate

    class Terminal:
        def __init__(self, **kwargs):
            pass

        async def step(self):
            assert state.stage == Stage.VISION
            if blocked:
                state.run_metadata["latest_guardian_gate"] = gate
            state.stage = Stage.COMPLETE

    monkeypatch.setattr("app.controller.RunLoop", Terminal)
    result = await controller._run_planning_loop_tail({}, cycle_index=1, total_cycles=5)
    assert result["ok"] is (not blocked)
    assert result["decision"] == "stop"
    assert state.stage == Stage.COMPLETE
    assert "completed" not in result["message"].lower()
    if blocked:
        assert result["failure_code"] == gate["reason_code"]
        assert "vision" in result["message"]
