"""Archive readers stay usable when the machine-specific robot package is absent."""

import asyncio
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest


def test_loading_archive_adapters_does_not_import_physical_task_provider():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
sys.modules["device_bridges.lerobot.providers"] = None
from device_bridges.lerobot import saved_runs
from app import qm_disposal
assert not any(name.startswith("device_bridges.lerobot.providers.") for name in sys.modules)
""",
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_missing_provider_cannot_issue_review_or_prove_disposal(monkeypatch):
    from device_bridges.lerobot import saved_runs
    from experiments.removal import AUTO_TASK

    monkeypatch.setitem(
        sys.modules,
        "device_bridges.lerobot.providers.rebot.runtime.console.rebot_tasks.model",
        None,
    )
    monkeypatch.setattr(
        saved_runs, "_request", lambda *a: pytest.fail("unexpected console request")
    )
    task = SimpleNamespace(task_id=AUTO_TASK, revision=2, target="physical")
    assert asyncio.run(saved_runs.removal_identity(2, AUTO_TASK)) is None
    assert asyncio.run(saved_runs._placement_snapshot({}, task)) is None
    with pytest.raises(ValueError, match="Rebot"):
        asyncio.run(saved_runs._check_pickup_task(task))
    record = dict(
        id="job",
        revision=2,
        status="SUCCEEDED",
        mode="planning",
        plan_only=False,
        finished_at="today",
        task_id=AUTO_TASK,
        snapshot={"id": AUTO_TASK},
        node_states={"root": "SUCCESS"},
    )
    receipt = saved_runs.receipt(record)
    assert receipt["robot_run_id"] == "job" and "utm_removal" not in receipt
