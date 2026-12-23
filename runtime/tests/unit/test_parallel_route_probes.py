"""Availability checks may overlap. Only the queue owner selects the next printer."""
import asyncio
import threading
from copy import deepcopy

import pytest

from app import specimen_pipeline as pipeline
from experiments.specimen_queue import Queue
from tests.unit.test_specimen_queue import OutOfOrder, plan, specimen


@pytest.mark.parametrize("primary,secondary,selected", [
    (True, True, "425"), (False, True, "450"), (True, ValueError("stale fallback"), "425"),
])
async def test_free_printers_probed_together_but_selected_in_review_order(
        tmp_path, primary, secondary, selected):
    cell = OutOfOrder(tmp_path, phase="acquisition", count=2)
    old = deepcopy(cell.plan)
    started = threading.Barrier(2, timeout=2)
    fallback = threading.Event()

    def probe(first, route):
        if cell.events:
            return True
        assert first["specimen_id"] == "piece-1"
        first["specimen_id"] = "local-copy"
        name = route["printer"]
        route["task"]["task_id"] = "local-copy"
        started.wait()
        if name == "425":
            assert fallback.wait(2)
            return primary
        fallback.set()
        if isinstance(secondary, Exception):
            raise secondary
        return secondary

    cell._route_available = probe
    assert (await cell.execute())["ok"]
    assert cell.plan == old
    assert cell.events[0] == ("send", 1, selected)
    assert [row[0] for row in cell.events] == ["send", "test", "design", "send", "test"]
    rows = Queue(tmp_path, cell._state, cell.plan).rows()
    assert rows[0]["route"] == next(route for route in old["routes"] if route["printer"] == selected)
    assert rows[0]["spec"]["specimen_id"] == "piece-1"


@pytest.mark.parametrize("interrupt", ["stop", "replace", "cancel", "primary_error"])
async def test_interrupted_probe_batch_cannot_reserve_or_send(tmp_path, interrupt):
    cell = OutOfOrder(tmp_path)
    original = cell._state
    entered = asyncio.Event()
    release = threading.Event()
    both = threading.Barrier(2, timeout=2)
    finished = []
    loop = asyncio.get_running_loop()

    def probe(first, route):
        both.wait()
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(2)
        finished.append(route["printer"])
        if interrupt == "primary_error" and route["printer"] == "425":
            raise ValueError("review changed")
        return True

    cell._route_available = probe
    task = asyncio.create_task(pipeline.run(cell, cell.plan, specimen(1), {}))
    try:
        await asyncio.wait_for(entered.wait(), timeout=3)
        assert not Queue(tmp_path, original, cell.plan).rows()
        if interrupt == "stop":
            original.stop_requested = True
        elif interrupt == "replace":
            cell._state = original.model_copy(deep=True)
        elif interrupt == "cancel":
            task.cancel()
            await asyncio.sleep(0)
    finally:
        release.set()
    if interrupt == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await task
    elif interrupt == "primary_error":
        with pytest.raises(ValueError, match="review changed"):
            await task
    else:
        with pytest.raises(RuntimeError, match="workflow controls"):
            await task
    assert sorted(finished) == ["425", "450"]
    assert not Queue(tmp_path, original, cell.plan).rows() and not cell.events


@pytest.mark.parametrize("shared", ["printer", "station", "width"])
async def test_single_slot_or_shared_resource_keeps_short_circuit_order(tmp_path, shared):
    cell = OutOfOrder(tmp_path, phase="acquisition", count=2)
    cell.plan = plan(limit=2, width=1 if shared == "width" else 2)
    left, right = cell.plan["routes"]
    if shared != "width":
        right[shared] = left[shared]
    seen = []
    def probe(first, route):
        seen.append(route["task"]["task_id"])
        return True

    cell._route_available = probe
    assert (await cell.execute())["ok"]
    assert seen == ["task-425", "task-425"]
