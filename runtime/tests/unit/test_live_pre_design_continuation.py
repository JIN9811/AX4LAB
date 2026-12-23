"""A resumed Live chat must not wait for the physical work or run it twice."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app.control.design import DesignHandoff
from orchestrator.state import Mode, OrchestratorState
from tests.unit.test_bambu_existing_specimen import fleet as fleet
from tests.unit.test_orchestrator_checkpoint import _planning_boundary_controller, deny_external as deny_external

pytestmark = pytest.mark.asyncio


async def test_chat_review_resumes_supplied_series_once_in_controller(tmp_path, monkeypatch):
    from app import rs_startup
    from device_bridges.printer_fleet import bridge

    owner, calls = _planning_boundary_controller(tmp_path, ["defer", "prepare_handoff"])
    owner._state.mode = Mode.LIVE
    monkeypatch.setattr(bridge, "printer_run_inputs", lambda state:
                        (state.run_id, "bench", {}, {"post_print_action": "lower_bed"}))
    request = dict(existing_specimen=True, specimen_size_mm=[50] * 3)
    inputs = dict(existing_specimen=True, size=[50] * 3, mtc_task="transfer",
                  cas_scale={"session_id": "fixture"}, qm100t_trial={"confirmed": True},
                  schedule=dict(width=1, limit=1, routes=[dict(printer="bench", task="transfer")],
                                removal={"task_id": "remove"}))
    entered, release = asyncio.Event(), asyncio.Event()

    async def design(**kwargs):
        entered.set()
        await release.wait()
        return request

    monkeypatch.setattr(owner, "_run_planning_design_stage", AsyncMock(side_effect=design))
    monkeypatch.setattr(rs_startup, "before_fabrication", AsyncMock())
    monkeypatch.setattr(owner, "_run_planning_specimen_stage", AsyncMock(return_value={}))
    monkeypatch.setattr(owner, "_run_planning_cycle_series", AsyncMock(return_value={"ok": True}))
    monkeypatch.setattr(owner, "_schedule_post_run_vllm_transition", Mock())
    initial = await owner._handoff_planning_to_design(goal="compress", constraints=request, workcell_inputs=inputs)
    assert initial["status"] == "deferred", initial
    assert not owner._planning_handoff_active()
    boundary = owner._state.run_metadata["orchestrator_planning_boundary"]
    run_id = owner._state.run_id
    reply = asyncio.create_task(owner._planning_message_locked(
        message="Reviewed; please continue", goal=None, constraints={}, session_id=None))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        assert reply.done(), "the chat reply still owns the hardware loop"
        started = await reply
        assert started["status"] == "started" and started["run_id"] == run_id
        task = owner._planning_handoff_task
        assert task is not reply and not task.done()
        assert owner._state.run_metadata["orchestrator_planning_boundary"] is boundary
        assert boundary["design_started"] and boundary["status"] == "consumed"
        assert started["session"]["is_running"]
        assert not (await owner._handoff_planning_to_design(
            goal="compress", constraints=boundary["constraints"], new_series=False))["ok"]
        assert task is owner._planning_handoff_task and len(calls) == 2
        owner._run_planning_specimen_stage.assert_not_awaited()
    finally:
        release.set()
        await reply
    assert (await task)["ok"]
    await asyncio.sleep(0)
    assert not owner._planning_handoff_active()
    owner._run_planning_design_stage.assert_awaited_once()
    owner._run_planning_specimen_stage.assert_awaited_once_with(request)
    owner._run_planning_cycle_series.assert_awaited_once()


async def test_retained_pickup_resumes_on_the_same_controller_task(fleet):
    from tests.unit.test_support_free_pickup import setup, authorize

    owner = DesignHandoff()
    state, view, inputs = setup(fleet)
    owner._state = state
    authorize(state, view, inputs)
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    boundary.update(status="consumed", constraints={"printer_profile_id": "bench"})
    tasks = []
    owner._planning_handoff_active = lambda: bool(tasks)
    owner._set_planning_handoff_task = tasks.append
    owner.planning_snapshot = lambda: {}
    owner._run_admitted_series = AsyncMock(return_value={"ok": True})
    decision = {"status": "prepared", "decision_id": "same"}
    result = await owner._continue_admitted_series(boundary, 1, decision, False, inputs)
    assert result["status"] == "started"
    task, = tasks
    assert (await task)["ok"]
    owner._run_admitted_series.assert_awaited_once_with(boundary, 1, decision)


@pytest.mark.parametrize("case", ["current_owner", "stop", "test_mode", "ordinary"])
async def test_continuation_preserves_existing_owner_and_control_checks(case):
    owner = DesignHandoff()
    state = owner._state = OrchestratorState(run_id="run", experiment_id="sample",
        mode=Mode.TEST if case == "test_mode" else Mode.LIVE)
    boundary = state.run_metadata["orchestrator_planning_boundary"] = dict(
        key="run:planning-design:fixture", status="consumed", workcell_review_required=True,
        constraints={"existing_specimen": case != "ordinary"})
    owner._planning_handoff_task = asyncio.current_task() if case == "current_owner" else None
    owner._planning_handoff_active = lambda: owner._planning_handoff_task is not None
    owner._set_planning_handoff_task = lambda task: setattr(owner, "_planning_handoff_task", task)
    owner.planning_snapshot = lambda: {}
    owner._active_safety_sources = lambda: []
    if case == "stop":
        owner._run_planning_design_stage = AsyncMock()
        result = await owner._continue_admitted_series(boundary, 1, None, False, {"existing_specimen": True})
        assert result["status"] == "started"
        state.stop_requested = True
        assert (await owner._planning_handoff_task)["status"] == "blocked"
        owner._run_planning_design_stage.assert_not_awaited()
    else:
        owner._run_admitted_series = AsyncMock(return_value={"status": "inline"})
        result = await owner._continue_admitted_series(boundary, 1, None, False, {"existing_specimen": True})
        assert result["status"] == "inline"
        owner._run_admitted_series.assert_awaited_once_with(boundary, 1, None)
