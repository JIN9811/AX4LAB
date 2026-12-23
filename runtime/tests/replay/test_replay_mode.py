"""Replay a completed virtual workcell trace through the public start path."""
import asyncio
from copy import deepcopy

import pytest

from orchestrator.state import Mode, Stage
from tests.virtual_cycle import virtual_controller


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external", "simulated_vision_process")
async def test_replay_mode_runs_after_test_trace(monkeypatch, tmp_path) -> None:
    controller = virtual_controller(monkeypatch, tmp_path, cycle_count=1)
    created = await controller.start(mode=Mode.TEST, goal="generate trace")
    assert created["ok"], created
    await asyncio.wait_for(controller._run_task, timeout=600)
    source = controller.snapshot()
    assert source["state"]["stage"] == Stage.COMPLETE.value and not source["is_running"]
    assert source["state"]["loop_count"] == 1
    trace = deepcopy(controller._last_completed_trace)
    assert trace
    event_ids = []
    broadcast = controller._broadcast_event

    async def observe(event):
        if event["event_type"] == "replay_event":
            event_ids.append(event["event_id"])
        await broadcast(event)

    monkeypatch.setattr(controller, "_broadcast_event", observe)
    replay_start = await controller.start(mode=Mode.REPLAY, goal="replay trace")
    assert replay_start["ok"], replay_start
    await asyncio.wait_for(controller._run_task, timeout=30 + len(trace) * .5)
    assert event_ids == [event["event_id"] for event in trace]
    assert controller._last_completed_trace == trace
    assert controller._state.stage == Stage.COMPLETE and controller._state.mode == Mode.REPLAY
    assert any(event.get("event_type") == "replay_complete" for event in controller.recent_events())
