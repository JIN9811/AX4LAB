import asyncio
import json
from dataclasses import replace

import pytest


@pytest.fixture
def api():
    from agents.harness import tasks
    return tasks


@pytest.fixture
def scope(api):
    return api.TaskScope("run-1", 1, "design", "inv-1", "rev-1")


async def spin_until(check):
    async with asyncio.timeout(2):
        while not check():
            await asyncio.sleep(0)


async def test_two_scopes_overlap_third_waits_and_results_are_detached(api, scope):
    pool = api.HarnessCoordinator()
    payload = {"items": []}
    entered = []
    release = [asyncio.Event() for _ in range(3)]

    async def worker(ctx):
        i = ctx.scope.loop_index
        ctx.payload["items"].append(i)
        entered.append(i)
        await release[i].wait()
        return ctx.payload

    jobs = [asyncio.create_task(pool.run(replace(scope, loop_index=i),
                api.TaskSpec("work", payload, worker))) for i in range(3)]
    try:
        await spin_until(lambda: len(entered) == 2)
        assert entered == [0, 1]
        assert pool.status()["active_count"] == pool.status()["max_tasks"] == 2
        assert pool.status()["queued_count"] == 1
        release[1].set()
        await spin_until(lambda: len(entered) == 3)
        for event in release:
            event.set()
        results = await asyncio.gather(*jobs)
        results[0]["items"].append(9)
        assert results == [{"items": [0, 9]}, {"items": [1]}, {"items": [2]}]
        assert payload == {"items": []}
    finally:
        for event in release:
            event.set()
        await asyncio.gather(*jobs, return_exceptions=True)


async def test_queued_and_active_cancel_never_publish_late_result(api, scope):
    pool = api.HarnessCoordinator(1)
    ids = {}
    events = []
    settled = []

    def emit(event):
        ids[event["name"]] = event["task_id"]
        events.append(event)

    async def stubborn(ctx):
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await asyncio.sleep(0)
            settled.append(ctx.task_id)
            return {"late": True}

    async def forbidden(ctx):
        pytest.fail("cancelled queued task entered its handler")

    a = asyncio.create_task(pool.run(scope, api.TaskSpec("active", {}, stubborn), emit=emit))
    b = asyncio.create_task(pool.run(scope, api.TaskSpec("queued", {}, forbidden), emit=emit))
    await spin_until(lambda: len(ids) == 2)
    assert not pool.cancel(replace(scope, module_id="elsewhere"), ids["active"])
    assert pool.cancel(scope, ids["queued"])
    with pytest.raises(asyncio.CancelledError):
        await b
    assert pool.status()["active_count"] == 1
    assert pool.cancel(scope, ids["active"])
    with pytest.raises(asyncio.CancelledError):
        await a
    assert settled == [ids["active"]]
    assert pool.status()["active_count"] == 0
    assert all(pool.snapshot(i)["status"] == "cancelled" for i in ids.values())
    assert not any(e["status"] == "completed" for e in events)


async def test_waiting_parents_yield_then_reacquire_and_children_keep_order(api, scope):
    pool = api.HarnessCoordinator()
    barrier = asyncio.Barrier(2)
    seen = []
    children = []
    release = asyncio.Event()

    async def child(ctx):
        children.append(ctx.payload["i"])
        assert pool.status()["active_count"] <= 2
        await release.wait()
        return ctx.payload

    async def parent(ctx):
        seen.append(ctx.task_id)
        await barrier.wait()
        with pytest.raises(RuntimeError, match="run_children"):
            await pool.run(scope, api.TaskSpec("nested", {}, child))
        results = await ctx.run_children([api.TaskSpec("child", {"i": i}, child)
                                          for i in (10, 20)])
        assert pool.snapshot(ctx.task_id)["status"] == "running"
        return {"values": [r["i"] for r in results]}

    both = asyncio.gather(*(pool.run(scope, api.TaskSpec("parent", {}, parent)) for _ in range(2)))
    try:
        await spin_until(lambda: len(children) >= 2)
        assert all(pool.snapshot(i)["status"] == "waiting_for_children" for i in seen)
        assert pool.status()["active_count"] == len(children) == 2
    finally:
        release.set()
    assert await asyncio.wait_for(both, 2) == [{"values": [10, 20]}] * 2


async def test_mailbox_yields_permit_deduplicates_and_rejects_terminal(api, scope):
    pool = api.HarnessCoordinator(1)
    ids = []

    async def receiver(ctx):
        ids.append(ctx.task_id)
        return await ctx.receive_message()

    task = asyncio.create_task(pool.run(scope, api.TaskSpec("receiver", {}, receiver)))
    await spin_until(lambda: ids and pool.snapshot(ids[0])["status"] == "waiting_for_input")
    assert pool.status()["active_count"] == 0

    async def sender(ctx):
        value = {"data": []}
        assert not pool.send_message(replace(scope, loop_index=2), ids[0], "m", value)
        assert pool.send_message(scope, ids[0], "m", value)
        value["data"].append(1)
        assert not pool.send_message(scope, ids[0], "m", value)
        return {}

    await pool.run(scope, api.TaskSpec("sender", {}, sender))
    assert await asyncio.wait_for(task, 2) == {"data": []}
    assert not pool.send_message(scope, ids[0], "another", {})


@pytest.mark.parametrize("failure", ["parent_cancel", "child_error"])
async def test_children_settle_before_owner_returns(api, scope, failure):
    pool = api.HarnessCoordinator()
    entered = asyncio.Event()
    settled = asyncio.Event()
    parent_id = []
    events = []

    async def slow(ctx):
        entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await asyncio.sleep(0)
            settled.set()
            return {"late": True}

    async def fail(ctx):
        await entered.wait()
        raise ValueError("child failed")

    async def parent(ctx):
        parent_id.append(ctx.task_id)
        children = [api.TaskSpec("slow", {}, slow)]
        if failure == "child_error":
            children.append(api.TaskSpec("fail", {}, fail))
        await ctx.run_children(children)
        pytest.fail("children must not succeed")

    work = asyncio.create_task(pool.run(scope, api.TaskSpec("parent", {}, parent), emit=events.append))
    await asyncio.wait_for(entered.wait(), 2)
    if failure == "parent_cancel":
        assert pool.cancel(scope, parent_id[0])
        error = asyncio.CancelledError
    else:
        error = ValueError
    with pytest.raises(error):
        await asyncio.wait_for(work, 2)
    assert settled.is_set() and pool.status()["active_count"] == 0
    assert [e for e in events if e["name"] == "slow"][-1]["status"] == "cancelled"


async def test_duplicate_idempotency_key_shares_one_execution_and_detaches_returns(api, scope):
    pool = api.HarnessCoordinator()
    entered = []
    release = asyncio.Event()

    async def worker(ctx):
        entered.append(1)
        await release.wait()
        return {"values": [1]}

    spec = api.TaskSpec("once", {"x": "private"}, worker)
    async def run(s=spec, owner=scope):
        return await pool.run(owner, s, idempotency_key="one")
    a, b = (asyncio.create_task(run()) for _ in range(2))
    await spin_until(lambda: entered)
    with pytest.raises(ValueError, match="conflict"):
        await run(replace(spec, payload={"x": "changed"}))
    release.set()
    first, second = await asyncio.gather(a, b)
    first["values"].append(2)
    assert second == await run() == {"values": [1]}
    assert len(entered) == 1
    await run(owner=replace(scope, invocation_id="new"))
    assert len(entered) == 2


async def test_persisted_metadata_survives_truncated_tail_and_observer_failure(api, scope, tmp_path):
    from agents.harness.journal import load_task_snapshots

    pool = api.HarnessCoordinator(1)
    secret = "private-prompt-or-error"
    observed = []
    async def emitter(event):
        observed.append(event["event_type"])
        raise RuntimeError("observer offline")

    async def ok(ctx):
        return {"result": secret}
    async def fail(ctx):
        raise ValueError(secret)
    async def wait(ctx):
        return await ctx.receive_message()

    async def run(name, handler):
        return await pool.run(scope, api.TaskSpec(name, {"prompt": secret}, handler),
                              journal_dir=tmp_path, emit=emitter)
    assert await run("ok", ok) == {"result": secret}
    with pytest.raises(ValueError, match=secret):
        await run("fail", fail)
    job = asyncio.create_task(run("wait", wait))
    await spin_until(lambda: "execution.task.waiting_for_input" in observed)
    records = {r["name"]: r for r in load_task_snapshots(tmp_path)}
    assert {k: r["status"] for k, r in records.items()} == {
        "ok": "completed", "fail": "failed", "wait": "interrupted"}
    assert pool.cancel(scope, records["wait"]["task_id"])
    with pytest.raises(asyncio.CancelledError):
        await job
    (path,) = tmp_path.rglob("*.jsonl")
    raw = path.read_text()
    assert secret not in raw and secret not in json.dumps(records)
    seq = [json.loads(line)["sequence"] for line in raw.splitlines()]
    assert seq == sorted(set(seq))
    with path.open("ab") as f:
        f.write(b'{"partial":')
    assert {r["name"]: r["status"] for r in load_task_snapshots(tmp_path)}["wait"] == "cancelled"
    # A new writer must not append a valid event to that torn JSON fragment.
    assert await run("later", ok) == {"result": secret}
    assert any(r["name"] == "later" for r in load_task_snapshots(tmp_path))


async def test_limits_and_unsafe_identifiers_do_not_start_handlers(api, scope, tmp_path):
    pool = api.HarnessCoordinator()
    async def forbidden(ctx):
        pytest.fail("invalid request admitted")
    for bad in [{"x": object()}, {5: "not-string"}, {"x": float("nan")},
                {"x": ("tuple",)}, {"x": "a" * (1024 * 1024)}]:
        with pytest.raises(ValueError):
            await pool.run(scope, api.TaskSpec("bad", bad, forbidden))
    with pytest.raises(ValueError):
        await pool.run(replace(scope, invocation_id="../escape"), api.TaskSpec("bad", {}, forbidden),
                       journal_dir=tmp_path)
    assert not list(tmp_path.iterdir())


async def test_mailbox_limits_and_child_depth_bound(api, scope):
    pool = api.HarnessCoordinator()
    ids = []
    release = asyncio.Event()
    async def wait(ctx):
        ids.append(ctx.task_id)
        await release.wait()
        return {}
    job = asyncio.create_task(pool.run(scope, api.TaskSpec("wait", {}, wait)))
    await spin_until(lambda: ids)
    with pytest.raises(ValueError):
        pool.send_message(scope, ids[0], "large", {"x": "x" * 65536})
    for i in range(32):
        assert pool.send_message(scope, ids[0], str(i), {})
    assert not pool.send_message(scope, ids[0], "overflow", {})
    release.set()
    await job

    depths = []
    async def nest(ctx):
        depths.append(pool.snapshot(ctx.task_id)["depth"])
        await ctx.run_children([api.TaskSpec("nest", {}, nest)])
        return {}
    with pytest.raises(ValueError, match="depth"):
        await asyncio.wait_for(pool.run(scope, api.TaskSpec("root", {}, nest)), 2)
    assert depths == [0, 1, 2, 3, 4]


async def test_bounded_active_and_terminal_records_do_not_rerun_expired_key(api, scope):
    pool = api.HarnessCoordinator()
    gate = asyncio.Event()
    calls = []
    async def wait(ctx):
        calls.append(ctx.task_id)
        await gate.wait()
        return {}
    spec = api.TaskSpec("work", {}, wait)
    held = [asyncio.create_task(pool.run(scope, spec, idempotency_key=str(i))) for i in range(128)]
    await spin_until(lambda: pool.status()["queued_count"] == 126)
    with pytest.raises(RuntimeError):
        await pool.run(scope, spec)
    gate.set()
    await asyncio.gather(*held)
    for _ in range(130):
        await pool.run(scope, spec)
    with pytest.raises(KeyError):
        pool.snapshot(calls[0])
    with pytest.raises(ValueError, match="expired"):
        await pool.run(scope, spec, idempotency_key="0")
    assert len(calls) == 258


def test_idle_pool_can_be_used_on_a_new_loop(api, scope):
    pool = api.HarnessCoordinator(1)
    async def run_all():
        async def worker(ctx):
            await asyncio.sleep(0)
            return ctx.payload
        return await asyncio.gather(*(pool.run(scope, api.TaskSpec("work", {"i": i}, worker))
                                      for i in (1, 2)))
    assert asyncio.run(run_all()) == asyncio.run(run_all()) == [{"i": 1}, {"i": 2}]


async def test_cancel_during_reacquisition_cannot_resume_handler_without_its_slot(api, scope):
    pool = api.HarnessCoordinator(1)
    receiver_ids = []
    resumed = []
    blocker = asyncio.Event()

    async def receive(ctx):
        receiver_ids.append(ctx.task_id)
        try:
            return await ctx.receive_message()
        except asyncio.CancelledError:
            # Cooperative handler cleanup is still user code: it needs a permit.
            resumed.append(pool.snapshot(ctx.task_id)["status"])
            return {}

    async def hold(ctx):
        pool.send_message(scope, receiver_ids[0], "wake", {})
        await blocker.wait()
        return {}

    first = asyncio.create_task(pool.run(scope, api.TaskSpec("receiver", {}, receive)))
    await spin_until(lambda: receiver_ids and pool.status()["active_count"] == 0)
    second = asyncio.create_task(pool.run(scope, api.TaskSpec("blocker", {}, hold)))
    await spin_until(lambda: pool.status()["queued_count"] == 1)
    try:
        assert pool.cancel(scope, receiver_ids[0])
        await asyncio.sleep(0)
        assert not resumed
    finally:
        blocker.set()
        await second
        await asyncio.gather(first, return_exceptions=True)
    assert resumed == ["running"]
    assert first.cancelled() and pool.status()["active_count"] == 0


async def test_busy_pool_rejects_other_loop_without_mutating_either_worker(api, scope):
    pool = api.HarnessCoordinator(1)
    ready = asyncio.Event()
    release = asyncio.Event()
    async def worker(ctx):
        ready.set()
        await release.wait()
        return {"ok": True}
    spec = api.TaskSpec("worker", {}, worker)
    owner = asyncio.create_task(pool.run(scope, spec))
    await asyncio.wait_for(ready.wait(), 1)
    try:
        with pytest.raises(RuntimeError, match="loop"):
            await asyncio.to_thread(asyncio.run, pool.run(scope, spec))
    finally:
        release.set()
    assert await owner == {"ok": True}


async def test_journal_sequence_across_invocations_and_restart(api, scope, tmp_path):
    from agents.harness.journal import load_task_snapshots
    async def ok(ctx):
        return {}
    for i in range(3):
        await api.HarnessCoordinator().run(replace(scope, invocation_id=f"inv-{i}"),
            api.TaskSpec("worker", {}, ok), journal_dir=tmp_path)
    snapshots = load_task_snapshots(tmp_path)
    assert [r["invocation_id"] for r in snapshots] == ["inv-0", "inv-1", "inv-2"]
    assert [r["sequence"] for r in snapshots] == [3, 6, 9]


def _held_descriptors(*paths):
    import os
    from pathlib import Path
    targets = [path.stat() for path in paths]
    held = []
    for description in Path("/proc/self/fd").iterdir():
        try:
            info = description.stat()
        except FileNotFoundError:
            continue
        if any(os.path.samestat(target, info) for target in targets):
            held.append(description.name)
    return held


@pytest.mark.parametrize("inspect", ["initial_scan", "snapshots"])
@pytest.mark.parametrize("failure", ["directory", "stream_construction", "fstat"])
def test_failed_journal_reader_releases_file_and_parent(tmp_path, monkeypatch, inspect, failure):
    from agents.harness import journal
    candidate = tmp_path / ("tasks-" + "0" * 64 + ".jsonl")
    if failure == "directory":
        candidate.mkdir()
    else:
        candidate.touch()
    reader = journal.Journal if inspect == "initial_scan" else journal.load_task_snapshots
    def unavailable(*args, **kwargs):
        raise OSError("synthetic failure opening journal stream")
    with monkeypatch.context() as patch:
        if failure != "directory":
            patch.setattr(journal.os, "fdopen" if failure == "stream_construction" else "fstat", unavailable)
        with pytest.raises((OSError, ValueError)):
            reader(tmp_path)
    assert _held_descriptors(tmp_path, candidate) == []


async def test_journal_anchor_released_after_owner_or_failed_initial_scan(api, scope, tmp_path):
    async def worker(ctx):
        assert len(_held_descriptors(tmp_path)) == 1
        return {}
    pool, spec = api.HarnessCoordinator(), api.TaskSpec("work", {}, worker)
    await pool.run(scope, spec, journal_dir=tmp_path)
    assert not _held_descriptors(tmp_path)
    records, = tmp_path.glob("tasks-*.jsonl")
    with records.open("ab") as stream:
        stream.write(b"not-json\n")
    with pytest.raises(json.JSONDecodeError):
        await pool.run(scope, spec, journal_dir=tmp_path)
    assert not _held_descriptors(tmp_path)


async def test_parent_cancel_during_failed_child_cleanup_waits_for_cleanup(api, scope):
    pool = api.HarnessCoordinator()
    ready, cleaning, release = (asyncio.Event() for _ in range(3))
    cleaned = []
    parent_ids = []

    async def slow(ctx):
        ready.set()
        try:
            await asyncio.Future()
        finally:
            cleaning.set()
            await release.wait()
            cleaned.append("child")

    async def fail(ctx):
        await ready.wait()
        raise ValueError("failed child")

    async def parent(ctx):
        parent_ids.append(ctx.task_id)
        try:
            await ctx.run_children([api.TaskSpec("slow", {}, slow), api.TaskSpec("fail", {}, fail)])
        finally:
            cleaned.append("parent")

    job = asyncio.create_task(pool.run(scope, api.TaskSpec("parent", {}, parent)))
    await asyncio.wait_for(cleaning.wait(), 1)
    assert pool.cancel(scope, parent_ids[0])
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(job, 1)
    assert cleaned == ["child", "parent"]


@pytest.mark.parametrize("operation", ["receive", "children"])
@pytest.mark.parametrize("failure", ["yield", "reenter"])
async def test_journal_failure_cannot_return_unpermitted_to_handler(
        api, scope, tmp_path, monkeypatch, operation, failure):
    pool = api.HarnessCoordinator(1)
    real_append = api.Journal.append
    waiting = asyncio.Event()
    observed = []
    ids = []

    def append(journal, metadata):
        if metadata["name"] == "parent":
            if metadata["status"].startswith("waiting_for_"):
                waiting.set()
                if failure == "yield":
                    raise OSError("fault injection on wait")
            if waiting.is_set() and metadata["status"] == "queued" and failure == "reenter":
                raise OSError("fault injection on reacquisition")
        return real_append(journal, metadata)

    monkeypatch.setattr(api.Journal, "append", append)
    async def child(ctx):
        return {}
    async def parent(ctx):
        ids.append(ctx.task_id)
        try:
            if operation == "receive":
                await ctx.receive_message()
            else:
                await ctx.run_children([api.TaskSpec("child", {}, child)])
        finally:
            observed.append(pool.status()["active_count"])

    job = asyncio.create_task(pool.run(scope, api.TaskSpec("parent", {}, parent),
                                       journal_dir=tmp_path))
    await asyncio.wait_for(waiting.wait(), 1)
    if operation == "receive" and failure == "reenter":
        assert pool.send_message(scope, ids[0], "wake", {})
    with pytest.raises(OSError):
        await asyncio.wait_for(job, 1)
    assert observed == [1]
    assert pool.status()["active_count"] == 0


@pytest.mark.parametrize("worker_outcome", ["completed", "cancelled", "failed"])
async def test_unconfirmed_terminal_record_fails_closed_and_does_not_rerun(
        api, scope, tmp_path, monkeypatch, worker_outcome):
    from agents.harness.journal import load_task_snapshots
    pool = api.HarnessCoordinator()
    real_append = api.Journal.append
    def append(journal, metadata):
        if metadata["status"] == worker_outcome:
            raise OSError("private filesystem detail")
        return real_append(journal, metadata)
    monkeypatch.setattr(api.Journal, "append", append)
    ids, events = [], []
    release = asyncio.Event()
    async def worker(ctx):
        ids.append(ctx.task_id)
        await release.wait()
        if worker_outcome == "failed":
            raise ValueError("worker error")
        return {"result": "private data"}

    spec = api.TaskSpec("work", {}, worker)
    async def run():
        return await pool.run(scope, spec, journal_dir=tmp_path, idempotency_key="only-once",
                              emit=events.append)
    first, duplicate = (asyncio.create_task(run()) for _ in range(2))
    await spin_until(lambda: ids)
    if worker_outcome == "cancelled":
        assert pool.cancel(scope, ids[0])
    release.set()
    original, concurrent = await asyncio.gather(first, duplicate, return_exceptions=True)
    if worker_outcome == "completed":
        assert isinstance(original, RuntimeError) and "journal" in str(original)
        assert type(original) is type(concurrent) and str(original) == str(concurrent)
    elif worker_outcome == "cancelled":
        assert isinstance(original, asyncio.CancelledError)
        assert isinstance(concurrent, asyncio.CancelledError)
    else:
        assert isinstance(original, ValueError) and str(original) == "worker error"
        assert isinstance(concurrent, RuntimeError) and "failed" in str(concurrent)
    with pytest.raises(type(concurrent)):
        await run()
    assert len(ids) == 1 and pool.status()["active_count"] == 0
    snapshot = pool.snapshot(ids[0])
    assert snapshot["status"] == ("cancelled" if worker_outcome == "cancelled" else "failed")
    assert snapshot["journal_status"] == "unconfirmed"
    assert events[-1] == snapshot
    assert not any(e["status"] == "completed" for e in events)
    assert load_task_snapshots(tmp_path)[0]["status"] == "interrupted"
