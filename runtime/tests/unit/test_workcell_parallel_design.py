"""Structured concurrency checks. No network requests or physical actions."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import main, rs_startup, workcell_display
from orchestrator.state import Mode, Stage, OrchestratorState


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


def arm(side):
    return dict(task_id="printer-scale-utm-" + side, target="physical", revision=13, mode="planning")


def cell(monkeypatch):
    state = OrchestratorState(run_id="a", experiment_id="e", mode=Mode.LIVE, stage=Stage.DESIGN)
    state.run_metadata["orchestrator_planning_boundary"] = dict(workcell_review_required=True, key="key")
    spec = dict(mtc_task=arm("left"), experiment_devices={"robot": "rs"}, device_revision=1,
                schedule=dict(routes=[dict(task=arm("left"), station="printer_left")]))
    c = SimpleNamespace(_state=state, _run_workcell=("key", spec))
    snapshot = {"revision": 1}
    monkeypatch.setattr(main.app.state.experiment_devices, "snapshot", lambda: dict(snapshot))
    return c, snapshot


@pytest.mark.parametrize("change", ["none", "stop", "inputs", "devices", "state", "fault"])
async def test_design_overlaps_inventory_and_stale_results_are_dropped(monkeypatch, change):
    c, snap = cell(monkeypatch)
    entered, started = asyncio.Event(), asyncio.Event()
    state = c._state

    async def inspect(*args):
        entered.set()
        await started.wait()
        if change == "fault":
            raise OSError("inventory unavailable")
        return {"issues": [], "routes": [arm("left")]}

    async def design():
        started.set()
        await entered.wait()
        view = workcell_display.project(state)
        assert view["phase"] == "checking" and view["station"] == "printer_left"
        assert not {"execution", "verified", "observation"}.intersection(view)
        if change == "devices":
            snap["revision"] = 2
        if change == "inputs":
            c._run_workcell[1]["device_revision"] = 2
        if change == "stop":
            state.stop_requested = True
        if change == "state":
            c._state = state.model_copy(deep=True)
        return "design"

    monkeypatch.setattr(rs_startup, "inspect_workcell", inspect)
    result, view = await asyncio.wait_for(rs_startup.design_and_inspect(c, design), 2)
    assert result == "design" and bool(view) == (change == "none")
    assert "rs_preparation" not in state.run_metadata


async def test_design_failure_drains_inspection(monkeypatch):
    c, _ = cell(monkeypatch)
    entered, done = asyncio.Event(), asyncio.Event()

    async def inspect(*args):
        try:
            entered.set()
            await asyncio.Future()
        finally:
            done.set()

    async def design():
        await entered.wait()
        raise ValueError("design failed")

    monkeypatch.setattr(rs_startup, "inspect_workcell", inspect)
    with pytest.raises(ValueError, match="design failed"):
        await asyncio.wait_for(rs_startup.design_and_inspect(c, design), 2)
    assert done.is_set()
    assert "rs_preparation" not in c._state.run_metadata


async def test_two_station_documents_start_together(monkeypatch):
    arrived = set()
    together = asyncio.Event()

    async def check(task):
        arrived.add(task.task_id)
        if len(arrived) == 2:
            together.set()
        await together.wait()

    monkeypatch.setattr(rs_startup.saved_runs, "_check_pickup_task", check)
    await asyncio.wait_for(rs_startup.verify_pickup_tasks(
        [dict(task=arm(side)) for side in ("left", "right")]), 2)
    assert arrived == {arm("left")["task_id"], arm("right")["task_id"]}


async def test_no_inventory_on_test_path(monkeypatch):
    c, _ = cell(monkeypatch)
    c._state.mode = Mode.TEST
    read = AsyncMock()
    monkeypatch.setattr(rs_startup, "inspect_workcell", read)
    assert await rs_startup.design_and_inspect(c, AsyncMock(return_value="test")) == ("test", None)
    read.assert_not_awaited()
