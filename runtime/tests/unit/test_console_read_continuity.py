"""Optional catalog and event details never override a known task status."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from device_bridges.lerobot import saved_runs, task_console


@pytest.mark.asyncio
@pytest.mark.parametrize("active", ["chosen", "missing"])
async def test_grasp_target_ignores_unrelated_incomplete_rows(monkeypatch, active):
    read = AsyncMock(return_value={"active_id": active, "items": [
        {"name": "old.stl"}, None, {"id": "chosen", "name": "saved.stl"}]})
    monkeypatch.setattr(task_console, "_read", read)
    if active == "missing":
        with pytest.raises(HTTPException, match="Invalid B601 STL catalog"):
            await task_console.b601_grasp_target()
    else:
        assert await task_console.b601_grasp_target() == {"name": "saved.stl"}
    read.assert_awaited_once_with("/grasp/stls")


@pytest.mark.asyncio
async def test_invalid_event_summary_keeps_authoritative_failure(monkeypatch):
    binding = dict(task_id="task", revision=3, mode="planning", target="physical")
    research = dict(run_id="run", experiment_id="exp", specimen_id="sample", loop_id="0")
    ident = "a" * 32
    get = AsyncMock(return_value=dict(id=ident, task_id="task", revision=3, mode="planning",
        execution_target="physical", research=dict(research, target="physical"),
        status="FAILED", error="Task failed", events=1))
    monkeypatch.setattr(saved_runs, "_request", get)
    result = await saved_runs._call("status", dict(mtc_task=binding, research=research, robot_run_id=ident))
    assert result["status"] == "FAILED" and result["error"] == "Task failed"
    assert result["robot_run_id"] == ident and "first_failure" not in result
    get.assert_awaited_once_with("GET", "/runs/" + ident, "physical")
