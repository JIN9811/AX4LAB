import asyncio
from dataclasses import FrozenInstanceError

import pytest

from agents.harness.context import (
    ContextBudget,
    ContextBudgetExceeded,
    harness_request_budget,
    prepare_harness_request,
)
from agents.harness.session import DecisionBudgetExhausted, DecisionSession, RoundBudget, StepResult


async def test_exhaustion_stops_at_exact_round_count():
    rounds = []

    async def step(round_budget):
        rounds.append(round_budget)
        return StepResult(done=False)

    with pytest.raises(DecisionBudgetExhausted):
        await DecisionSession(max_rounds=2, timeout_s=1, total_timeout_s=10).run(step)
    assert rounds == [RoundBudget(1, 1), RoundBudget(2, 1)]


async def test_terminal_result_short_circuits_without_rebuilding_value():
    terminal = StepResult(done=True, value={"selected": 2})

    async def step(round_budget):
        assert round_budget.index == 1
        return terminal

    assert await DecisionSession(6, 1, 10).run(step) is terminal


@pytest.mark.parametrize(
    "settings",
    [(True, 1, 1), (0, 1, 1), (1.5, 1, 1), (2, False, 1), (2, -1, 1),
     (2, float("nan"), 1), (2, float("inf"), 1), (2, 1, float("nan")),
     (2, 1, 0), (2, 1, True), (2, 10**500, 1)],
)
def test_invalid_decision_limits(settings):
    with pytest.raises(ValueError):
        DecisionSession(*settings)


@pytest.mark.parametrize("swallow_cancellation", [False, True])
async def test_round_timeout_never_retries_or_accepts_a_late_result(swallow_cancellation):
    calls = []

    async def step(round_budget):
        calls.append(round_budget.index)
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            if not swallow_cancellation:
                raise
            return StepResult(done=True, value="late")

    with pytest.raises(TimeoutError):
        await DecisionSession(4, 0.05, 30).run(step)
    assert calls == [1]


async def test_remaining_total_budget_shrinks_next_round_and_stops_it():
    rounds = []

    async def step(round_budget):
        rounds.append(round_budget)
        if round_budget.index == 1:
            await asyncio.sleep(0.01)
            return StepResult(done=False)
        await asyncio.Future()

    with pytest.raises(TimeoutError):
        await DecisionSession(4, 5, 0.25).run(step)
    assert [item.index for item in rounds] == [1, 2]
    assert 0 < rounds[1].timeout_s < rounds[0].timeout_s <= 0.25


async def test_step_timeout_propagates_without_retry():
    failure = TimeoutError("upstream timeout")

    async def step(round_budget):
        assert round_budget.index == 1
        raise failure

    with pytest.raises(TimeoutError) as caught:
        await DecisionSession(4, 2, 5).run(step)
    assert caught.value is failure


@pytest.mark.parametrize("swallow_cancellation", [False, True])
async def test_cancellation_settles_step_without_returning_success(swallow_cancellation):
    started = asyncio.Event()
    finished = asyncio.Event()
    calls = []

    async def step(round_budget):
        calls.append(round_budget.index)
        try:
            started.set()
            await asyncio.Future()
        except asyncio.CancelledError:
            if not swallow_cancellation:
                raise
            asyncio.current_task().uncancel()
            await asyncio.sleep(0)
            return StepResult(done=True, value="late")
        finally:
            finished.set()

    job = asyncio.create_task(DecisionSession(4, 3, 4).run(step))
    async with asyncio.timeout(2):
        try:
            await started.wait()
        finally:
            job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
    assert calls == [1]
    assert finished.is_set()


@pytest.mark.parametrize("expire", [False, True])
async def test_repeated_cancellation_preserves_stop_reason_until_step_settles(expire):
    started = asyncio.Event()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    calls = []
    cleanup_interruptions = []

    async def step(round_budget):
        calls.append(round_budget.index)
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cleaning.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cleanup_interruptions.append(round_budget.index)
            return StepResult(done=True, value="late")

    job = asyncio.create_task(DecisionSession(4, 0.05 if expire else 2, 3).run(step))
    expected = TimeoutError if expire else asyncio.CancelledError
    async with asyncio.timeout(2):
        try:
            await started.wait()
            if not expire:
                job.cancel("original cancellation")
            await cleaning.wait()
            for _ in range(2):
                job.cancel("repeated cancellation")
                await asyncio.sleep(0)
                assert not job.done(), "the owner must retain the step until cleanup finishes"
        finally:
            release.set()
            with pytest.raises(expected) as error:
                await job
    if not expire:
        assert error.value.args == ("original cancellation",)
    assert cleanup_interruptions == []
    assert calls == [1]


async def test_independent_sessions_keep_observations_and_results_separate():
    both_started = asyncio.Barrier(2)

    async def decide(label):
        observations = []

        async def step(round_budget):
            observations.append((label, round_budget.index))
            if round_budget.index == 1:
                await both_started.wait()
                return StepResult(done=False)
            return StepResult(done=True, value=observations)

        return await DecisionSession(2, 2, 3).run(step)

    first, second = await asyncio.gather(decide("A"), decide("B"))
    assert first.value == [("A", 1), ("A", 2)]
    assert second.value == [("B", 1), ("B", 2)]


@pytest.mark.parametrize(
    "settings",
    [(True, 1, 1), (3.0, 1, 1), (3, 1.0, 1), (6, True, 1), (5, 1, False),
     (10, 2, float("nan")), (0, 1, 1), (4, 0, 1), (4, 1, 0), (4, 1, -1),
     (4, 3, 1), (4, 4, 1)],
)
def test_invalid_context_limits(settings):
    with pytest.raises(ValueError):
        ContextBudget(*settings)


def test_context_policy_is_immutable_with_default_reservations():
    policy = ContextBudget(4096)
    assert (policy.reserved_output_tokens, policy.overhead_tokens) == (2048, 1024)
    with pytest.raises(FrozenInstanceError):
        policy.overhead_tokens = 1


@pytest.mark.parametrize("metadata", [None, {}, {"max_tokens": 3, "options": {"temperature": 0.2}}])
def test_absent_policy_keeps_metadata_identity_even_with_images(metadata):
    prepared = prepare_harness_request("system", "user", images=[object()], metadata=metadata)
    assert prepared is metadata


def test_request_budget_counts_full_rendered_system_and_korean_json():
    metadata = {"options": {"temperature": 0.2}, "harness_budget": {"ignored": "prior receipt"}}
    with harness_request_budget(ContextBudget(32, reserved_output_tokens=8, overhead_tokens=5)):
        prepared = prepare_harness_request("sys", '{"지금":"가"}', images=[], metadata=metadata)
    # 3 system bytes + 16 user bytes, plus 5 framing / 8 reserved output, exactly fits.
    assert prepared is not metadata
    assert prepared["options"] == {"temperature": 0.2}
    assert metadata == {
        "options": {"temperature": 0.2},
        "harness_budget": {"ignored": "prior receipt"},
    }
    assert prepared["harness_budget"] == {
        "accounting": "utf8_bytes_plus_overhead",
        "prompt_utf8_bytes": 19,
        "overhead_tokens": 5,
        "context_window_tokens": 32,
        "reserved_output_tokens": 8,
        "output_cap_tokens": 8,
    }


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        (None, {"max_tokens": 8}),
        ({"max_tokens": 20}, {"max_tokens": 8}),
        ({"max_tokens": 5}, {"max_tokens": 5}),
        ({"max_completion_tokens": 5}, {"max_tokens": 5, "max_completion_tokens": 5}),
        (
            {"max_tokens": 4, "max_completion_tokens": 7},
            {"max_tokens": 4, "max_completion_tokens": 4},
        ),
        (
            {"max_tokens": 7, "max_completion_tokens": 4},
            {"max_tokens": 4, "max_completion_tokens": 4},
        ),
    ],
)
def test_output_cap_honors_smaller_provider_or_request_limit(metadata, expected):
    with harness_request_budget(ContextBudget(32, 8, 5)):
        prepared = prepare_harness_request("sys", "body", images=None, metadata=metadata)
    receipt = prepared.pop("harness_budget")
    assert prepared == expected
    assert receipt["output_cap_tokens"] == expected["max_tokens"]


@pytest.mark.parametrize("provider_cap", [False, -1, 0, 1.5])
def test_enabled_metadata_refuses_malformed_provider_cap(provider_cap):
    with harness_request_budget(ContextBudget(32, 8, 5)):
        with pytest.raises(ValueError):
            prepare_harness_request(
                "sys", "body", images=None, metadata={"max_tokens": provider_cap},
            )


@pytest.mark.parametrize(("window", "images"), [(31, None), (32, [object()])])
def test_oversize_or_image_request_never_reaches_backend(window, images):
    def backend(**request):
        pytest.fail("backend invoked for an invalid request")

    with harness_request_budget(ContextBudget(window, 8, 5)):
        with pytest.raises(ContextBudgetExceeded):
            # A smaller per-call output cap doesn't free the declared reservation.
            backend(metadata=prepare_harness_request(
                "sys", '{"지금":"가"}', images=images, metadata={"max_tokens": 2},
            ))


async def test_context_budget_nested_restoration_and_sibling_isolation():
    barrier = asyncio.Barrier(3)
    metadata = {"task_type": "test"}

    def prepare():
        return prepare_harness_request("sys", "body", images=None, metadata=metadata)

    async def with_policy(cap):
        with harness_request_budget(ContextBudget(64, cap, 5)):
            await barrier.wait()
            assert prepare()["max_tokens"] == cap
            with pytest.raises(RuntimeError, match="nested error"):
                with harness_request_budget(ContextBudget(64, 2, 5)):
                    assert prepare()["max_tokens"] == 2
                    raise RuntimeError("nested error")
            assert prepare()["max_tokens"] == cap
        assert prepare() is metadata

    async def without_policy():
        await barrier.wait()
        assert prepare() is metadata

    async with asyncio.timeout(2):
        await asyncio.gather(with_policy(4), with_policy(8), without_policy())
