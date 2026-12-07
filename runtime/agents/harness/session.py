"""Bound asynchronous decision rounds without owning their domain or transport."""

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


class DecisionBudgetExhausted(RuntimeError):
    """The last permitted round completed without a terminal result."""


@dataclass(frozen=True)
class RoundBudget:
    index: int
    timeout_s: float


@dataclass(frozen=True)
class StepResult:
    done: bool
    value: Any = None


def _positive_timeout(name: str, value: float) -> float:
    message = f"{name} must be a positive finite number"
    if type(value) not in (int, float):
        raise ValueError(message)
    try:
        seconds = float(value)
    except OverflowError as exc:
        raise ValueError(message) from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(message)
    return seconds


async def _cancel_and_settle(work: asyncio.Task[StepResult]) -> None:
    work.cancel()
    settled = asyncio.gather(work, return_exceptions=True)
    while not settled.done():
        try:
            await asyncio.shield(settled)
        except asyncio.CancelledError:
            # Keep ownership without interrupting cleanup or replacing its trigger.
            continue


class DecisionSession:
    """Run one callback per permitted round until it returns a terminal result.

    Deadlines bound round admission and result acceptance. Callback cancellation
    is cooperative: cleanup can exceed a deadline, and the session retains its
    callback until it settles before propagating the original timeout or cancellation.
    """

    def __init__(self, max_rounds: int, timeout_s: float, total_timeout_s: float):
        if type(max_rounds) is not int or max_rounds <= 0:
            raise ValueError("max_rounds must be a positive integer")
        self._max_rounds = max_rounds
        self._timeout_s = _positive_timeout("timeout_s", timeout_s)
        self._total_timeout_s = _positive_timeout("total_timeout_s", total_timeout_s)

    async def run(self, step: Callable[[RoundBudget], Awaitable[StepResult]]) -> StepResult:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._total_timeout_s

        async def invoke(budget: RoundBudget, cutoff: float) -> StepResult:
            if loop.time() >= cutoff:
                raise TimeoutError("Decision round deadline expired")
            return await step(budget)

        for index in range(1, self._max_rounds + 1):
            now = loop.time()
            remaining = min(self._timeout_s, deadline - now)
            if remaining <= 0:
                raise TimeoutError("Decision session deadline expired")
            round_deadline = min(deadline, now + remaining)

            # Own the cancellation boundary. A callback can clean up or even
            # suppress cancellation, but its late value is never accepted.
            work = asyncio.create_task(invoke(RoundBudget(index, remaining), round_deadline))
            try:
                async with asyncio.timeout_at(round_deadline):
                    result = await asyncio.shield(work)
            except (asyncio.CancelledError, TimeoutError):
                await _cancel_and_settle(work)
                raise
            if loop.time() >= round_deadline:
                raise TimeoutError("Decision round deadline expired")
            if result.done:
                return result
        raise DecisionBudgetExhausted("Decision session exhausted its permitted rounds")
