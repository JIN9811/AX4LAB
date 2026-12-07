from __future__ import annotations

import asyncio

import pytest

from backends.llm_lease import LLMLeaseBusy, LLMLeaseCoordinator


@pytest.mark.asyncio
async def test_higher_priority_waiter_runs_before_background_waiter() -> None:
    lease = LLMLeaseCoordinator(max_concurrency=1)
    order: list[str] = []
    release_holder = asyncio.Event()

    async def holder() -> None:
        async with lease.acquire(priority=10, owner="workflow"):
            order.append("workflow")
            await release_holder.wait()

    async def waiter(owner: str, priority: int) -> None:
        async with lease.acquire(priority=priority, owner=owner):
            order.append(owner)

    holder_task = asyncio.create_task(holder())
    await asyncio.sleep(0)
    background_task = asyncio.create_task(waiter("reconciliation", 30))
    await asyncio.sleep(0)
    chat_task = asyncio.create_task(waiter("operator-chat", 20))
    await asyncio.sleep(0)
    release_holder.set()
    await asyncio.gather(holder_task, background_task, chat_task)

    assert order == ["workflow", "operator-chat", "reconciliation"]


@pytest.mark.asyncio
async def test_nonblocking_background_lease_skips_when_busy() -> None:
    lease = LLMLeaseCoordinator(max_concurrency=1)

    async with lease.acquire(priority=10, owner="workflow"):
        with pytest.raises(LLMLeaseBusy):
            async with lease.acquire(priority=30, owner="reconciliation", wait=False):
                raise AssertionError("busy lease must not be entered")

    status = lease.status()
    assert status["active"] is False
    assert status["waiting"] == []


@pytest.mark.asyncio
async def test_cancelled_waiter_is_removed() -> None:
    lease = LLMLeaseCoordinator(max_concurrency=1)
    entered = asyncio.Event()

    async with lease.acquire(priority=10, owner="workflow"):
        task = asyncio.create_task(_wait_for_lease(lease, entered))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert lease.status()["waiting"] == []


async def _wait_for_lease(lease: LLMLeaseCoordinator, entered: asyncio.Event) -> None:
    async with lease.acquire(priority=30, owner="background"):
        entered.set()


async def _hold(lease, owner, entered, release, *, priority=10, exclusive=False):
    async with lease.acquire(priority, owner, exclusive=exclusive):
        entered.set()
        await release.wait()


async def _cancel_tasks(*tasks):
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_two_default_calls_overlap_and_third_waits_until_one_finishes():
    lease = LLMLeaseCoordinator()
    entered = [asyncio.Event() for _ in range(3)]
    release = [asyncio.Event() for _ in range(3)]
    # Repeated owner labels must not merge two independent calls.
    tasks = [asyncio.create_task(_hold(lease, 'shared-owner', entered[i], release[i]))
             for i in range(3)]
    try:
        await asyncio.wait_for(asyncio.gather(entered[0].wait(), entered[1].wait()), 1)
        assert not entered[2].is_set()
        status = lease.status()
        assert status['active'] and status['active_count'] == 2
        assert status['max_concurrency'] == 2
        assert len(status['active_requests']) == 2
        assert len(status['waiting']) == 1
        # Complete out of order; the older request still owns its slot.
        release[1].set()
        await tasks[1]
        await asyncio.wait_for(entered[2].wait(), 1)
        assert not tasks[0].done()
        assert lease.status()['active_count'] == 2
        release[2].set()
        await tasks[2]
        assert lease.status()['active'] and lease.status()['active_owner'] == 'shared-owner'
        assert lease.status()['active_count'] == 1
    finally:
        await _cancel_tasks(*tasks)
    assert lease.status()['active_count'] == 0
    assert lease.status()['waiting'] == []


async def test_nonblocking_second_call_uses_available_slot_but_third_is_busy():
    lease = LLMLeaseCoordinator()
    async with lease.acquire(10, 'first'):
        async with lease.acquire(10, 'second', wait=False):
            with pytest.raises(LLMLeaseBusy):
                async with lease.acquire(0, 'third', wait=False):
                    pytest.fail('third call must wait')


async def test_priority_is_preserved_when_two_slots_are_occupied():
    lease = LLMLeaseCoordinator(max_concurrency=2)
    background_entered, urgent_entered = asyncio.Event(), asyncio.Event()
    release = asyncio.Event()
    tasks = []
    try:
        async with lease.acquire(10, 'holder-1'):
            async with lease.acquire(10, 'holder-2'):
                tasks.append(asyncio.create_task(_hold(lease, 'background', background_entered, release, priority=30)))
                tasks.append(asyncio.create_task(_hold(lease, 'guardian', urgent_entered, release, priority=0)))
                await asyncio.sleep(0)
                assert not background_entered.is_set() and not urgent_entered.is_set()
            await asyncio.wait_for(urgent_entered.wait(), 1)
            assert not background_entered.is_set()
            with pytest.raises(LLMLeaseBusy):
                async with lease.acquire(0, 'bypass', wait=False):
                    pytest.fail('nonblocking call must not bypass queued work')
    finally:
        await _cancel_tasks(*tasks)


@pytest.mark.parametrize('holders', [1, 2])
async def test_exclusive_nonblocking_call_rejects_any_active_inference(holders):
    from contextlib import AsyncExitStack
    lease = LLMLeaseCoordinator(max_concurrency=2)
    async with AsyncExitStack() as stack:
        for i in range(holders):
            await stack.enter_async_context(lease.acquire(10, f'inference-{i}'))
        with pytest.raises(LLMLeaseBusy):
            async with lease.acquire(30, 'model-stop', wait=False, exclusive=True):
                pytest.fail('model lifecycle must wait for all inference')


async def test_queued_exclusive_drains_active_calls_before_admitting_more():
    lease = LLMLeaseCoordinator(max_concurrency=2)
    exclusive_entered, normal_entered = asyncio.Event(), asyncio.Event()
    exclusive_release, normal_release = asyncio.Event(), asyncio.Event()
    tasks = []
    try:
        async with lease.acquire(10, 'inference'):
            tasks.append(asyncio.create_task(_hold(lease, 'model-stop', exclusive_entered, exclusive_release, priority=30, exclusive=True)))
            await asyncio.sleep(0)
            tasks.append(asyncio.create_task(_hold(lease, 'later-inference', normal_entered, normal_release, priority=0)))
            await asyncio.sleep(0)
            assert not normal_entered.is_set() and not exclusive_entered.is_set()
            with pytest.raises(LLMLeaseBusy):
                async with lease.acquire(0, 'nonblocking', wait=False):
                    pytest.fail('queued lifecycle must drain existing calls')
        await asyncio.wait_for(exclusive_entered.wait(), 1)
        assert not normal_entered.is_set()
        assert lease.status()['exclusive']
        with pytest.raises(LLMLeaseBusy):
            async with lease.acquire(0, 'blocked', wait=False):
                pytest.fail('exclusive lifecycle blocks all inference')
        exclusive_release.set()
        await asyncio.wait_for(normal_entered.wait(), 1)
        assert not lease.status()['exclusive']
    finally:
        await _cancel_tasks(*tasks)


async def test_cancelled_exclusive_waiter_does_not_strand_available_slot():
    lease = LLMLeaseCoordinator(max_concurrency=2)
    entered, release = asyncio.Event(), asyncio.Event()
    tasks = []
    try:
        async with lease.acquire(10, 'active'):
            exclusive = asyncio.create_task(_hold(lease, 'exclusive', asyncio.Event(), release, exclusive=True))
            tasks.append(exclusive)
            await asyncio.sleep(0)
            normal = asyncio.create_task(_hold(lease, 'normal', entered, release))
            tasks.append(normal)
            await asyncio.sleep(0)
            assert not entered.is_set()
            exclusive.cancel()
            with pytest.raises(asyncio.CancelledError):
                await exclusive
            await asyncio.wait_for(entered.wait(), 1)
            assert lease.status()['active_count'] == 2
    finally:
        await _cancel_tasks(*tasks)
    assert lease.status()['waiting'] == []


async def test_backend_exception_releases_only_its_own_slot():
    lease = LLMLeaseCoordinator(max_concurrency=2)
    async with lease.acquire(10, 'retained'):
        with pytest.raises(RuntimeError, match='backend failure'):
            async with lease.acquire(10, 'failed'):
                raise RuntimeError('backend failure')
        assert lease.status()['active_count'] == 1
        assert lease.status()['active_owner'] == 'retained'
        async with lease.acquire(10, 'replacement', wait=False):
            assert lease.status()['active_count'] == 2


@pytest.mark.parametrize('capacity', [0, -1, True, 1.5, '2'])
def test_invalid_capacity_is_rejected(capacity):
    with pytest.raises(ValueError):
        LLMLeaseCoordinator(max_concurrency=capacity)

