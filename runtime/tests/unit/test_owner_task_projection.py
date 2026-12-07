"""A run's task projection is read-only, redacted attempt metadata."""

import asyncio
import json
from dataclasses import replace

import pytest

from agents.harness.journal import Journal
from agents.harness.tasks import HarnessCoordinator, TaskScope, TaskSpec


@pytest.mark.asyncio
async def test_projection_keeps_live_parentage_and_recovers_interrupted_attempts(tmp_path):
    from agents.harness.projection import project_run_tasks

    scope = TaskScope("observed-run", 3, "design", "try-4", "input-r1", "graph-r1", "choose")
    secret = "task-projection-private"
    child_started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def child(task):
        calls.append(task.task_id)
        child_started.set()
        await release.wait()
        return {"result": secret}

    async def parent(task):
        calls.append(task.task_id)
        await task.run_children([TaskSpec("read", {"input": secret}, child)])
        return {"result": secret}

    pool = HarnessCoordinator()
    work = asyncio.create_task(pool.run(scope, TaskSpec("root", {"prompt": secret}, parent), journal_dir=tmp_path))
    try:
        await asyncio.wait_for(child_started.wait(), 2)
        live = await project_run_tasks(scope.run_id, coordinator=pool, journal_directory=tmp_path)
        assert live == await project_run_tasks(scope.run_id, coordinator=pool, journal_directory=tmp_path)
        rows = {row["name"]: row for row in live}
        assert rows["root"] == {
            "schema_version": 1, "run_id": "observed-run", "loop_index": 3, "module_id": "design",
            "invocation_id": "try-4", "graph_revision": "graph-r1", "input_revision": "input-r1",
            "node_id": "choose", "task_id": calls[0], "parent_task_id": None, "name": "root",
            "depth": 0, "status": "waiting_for_children", "event_type": "execution.task.waiting_for_children",
            "sequence": 3,
        }
        assert rows["read"]["parent_task_id"] == calls[0] and rows["read"]["task_id"] == calls[1]
        assert rows["read"]["depth"] == 1 and rows["read"]["status"] == "running"
        restarted = HarnessCoordinator()
        assert {row["status"] for row in await project_run_tasks(scope.run_id, coordinator=restarted,
                                                                 journal_directory=tmp_path)} == {"interrupted"}
        assert restarted.status()["active_count"] == 0
    finally:
        release.set()
        await asyncio.wait_for(work, 2)

    journal = Journal(tmp_path)
    try:
        terminal = journal.append({**pool.snapshot(calls[1]), "raw_input": secret, "reason": secret,
                                   "provider_url": "https://private.invalid", "body": {"token": secret}})
        journal.append({**terminal, "run_id": "foreign-run", "task_id": "another-task"})
        journal.append({**terminal, "run_id": "foreign-run"})  # A colliding ID cannot mask this run's earlier row.
    finally:
        journal.close()
    # Foreign live history and a torn tail are also irrelevant to this read.
    async def foreign(_):
        return {}
    await pool.run(replace(scope, run_id="foreign-run"), TaskSpec("foreign", {}, foreign))
    for path in tmp_path.glob("*.jsonl"):
        with path.open("ab") as stream:
            stream.write(b'{"incomplete":')
    assert len(await project_run_tasks(scope.run_id, coordinator=pool, journal_directory=tmp_path)) == 2
    durable = await project_run_tasks(scope.run_id, coordinator=restarted, journal_directory=tmp_path)
    assert {row["task_id"] for row in durable} == set(calls)
    assert {row["status"] for row in durable} == {"completed"}
    assert {row["task_id"]: row["sequence"] for row in durable}[calls[1]] == terminal["sequence"]
    assert not any(value in json.dumps(durable) for value in (secret, "private.invalid", "incomplete", "token"))


@pytest.mark.asyncio
async def test_unconfirmed_live_terminal_overrides_durable_interrupted_on_refresh(tmp_path, monkeypatch):
    from agents.harness.projection import project_run_tasks

    scope = TaskScope("observed-run", 0, "design", "try-1", "input-r1")
    pool = HarnessCoordinator()
    real_append = Journal.append
    def append(journal, metadata):
        if metadata["status"] == "completed":
            raise OSError("private-journal-error")
        return real_append(journal, metadata)
    monkeypatch.setattr(Journal, "append", append)
    calls = []
    async def worker(task):
        calls.append(task.task_id)
        return {"output": "private-result"}

    with pytest.raises(RuntimeError, match="journal"):
        await pool.run(scope, TaskSpec("only-once", {}, worker), journal_dir=tmp_path)
    (live,) = await project_run_tasks(scope.run_id, coordinator=pool, journal_directory=tmp_path)
    assert [live[key] for key in ("task_id", "status", "sequence", "journal_status")] == [
        calls[0], "failed", None, "unconfirmed"]
    restarted = HarnessCoordinator()
    (durable,) = await project_run_tasks(scope.run_id, coordinator=restarted, journal_directory=tmp_path)
    assert [durable[key] for key in ("task_id", "status", "sequence")] == [calls[0], "interrupted", 2]
    assert "journal_status" not in durable and len(calls) == 1
