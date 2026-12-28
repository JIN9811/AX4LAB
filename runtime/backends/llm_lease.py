"""Priority-aware cooperative lease for shared LLM inference capacity."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from typing import AsyncIterator


GUARDIAN_PRIORITY = 0
WORKFLOW_PRIORITY = 10
OPERATOR_CHAT_PRIORITY = 20
RECONCILIATION_PRIORITY = 30

_scheduled = ContextVar("scheduled_inference", default=None)


@contextmanager
def scheduled_inference(record, *, background):
    """Measure the current graph branch without changing other sessions."""
    token = _scheduled.set((record, background))
    try:
        yield
    finally:
        _scheduled.reset(token)


class LLMLeaseBusy(RuntimeError):
    """Raised when a non-blocking lease cannot be acquired immediately."""


@dataclass(frozen=True, slots=True)
class _Waiter:
    ticket: int
    priority: int
    owner: str
    exclusive: bool = False
    conserve: bool = False


class LLMLeaseCoordinator:
    """Bound concurrent inference while reserving exclusive model lifecycle access."""

    def __init__(self, max_concurrency: int = 2) -> None:
        if type(max_concurrency) is not int or max_concurrency < 1:
            raise ValueError("max_concurrency must be a positive integer")
        self._max_concurrency = max_concurrency
        self._condition = asyncio.Condition()
        self._waiters: list[_Waiter] = []
        self._active: dict[int, _Waiter] = {}
        self._next_ticket = 0
        self._last_owner = ""
        self._last_priority: int | None = None

    @asynccontextmanager
    async def acquire(
        self, priority: int, owner: str, *, wait: bool = True, exclusive: bool = False,
    ) -> AsyncIterator[None]:
        scope = _scheduled.get()
        if scope and scope[1] and priority == WORKFLOW_PRIORITY and not exclusive:
            # Optional planning cannot overtake the test in progress.
            priority = WORKFLOW_PRIORITY + 1
        start = monotonic()
        waiter = await self._enter(
            priority=int(priority), owner=str(owner or "anonymous"), wait=wait, exclusive=exclusive,
        )
        granted = monotonic()
        if scope:
            scope[0]["calls"] += 1
            scope[0]["lease_wait_s"] += granted - start
        try:
            yield
        finally:
            if scope:
                scope[0]["lease_held_s"] += monotonic() - granted
            await self._leave(waiter)

    def _has_capacity(self, waiter: _Waiter) -> bool:
        if waiter.exclusive:
            return not self._active
        if waiter.conserve and any(item.conserve for item in self._active.values()):
            return False
        return (len(self._active) < self._max_concurrency
                and not any(item.exclusive for item in self._active.values()))

    def _next_waiter(self) -> _Waiter:
        # A queued lifecycle operation drains existing inference before new
        # requests are admitted. Otherwise an ongoing stream could starve it.
        exclusive = [item for item in self._waiters if item.exclusive]
        eligible = [w for w in self._waiters if self._has_capacity(w)]
        return min(exclusive or eligible or self._waiters, key=lambda item: (item.priority, item.ticket))

    async def _enter(self, *, priority: int, owner: str, wait: bool, exclusive: bool) -> _Waiter:
        async with self._condition:
            scope = _scheduled.get()
            conserve = bool(scope and scope[1] and scope[0].get("conserve") and priority > WORKFLOW_PRIORITY)
            waiter = _Waiter(ticket=self._next_ticket, priority=priority, owner=owner,
                             exclusive=exclusive, conserve=conserve)
            self._next_ticket += 1
            if not wait:
                if not self._has_capacity(waiter) or self._waiters:
                    active_owner = next(iter(self._active.values())).owner if self._active else "queued"
                    raise LLMLeaseBusy(f"LLM lease busy: owner={active_owner}")
                self._active[waiter.ticket] = waiter
                return waiter
            self._waiters.append(waiter)
            try:
                while not self._has_capacity(waiter) or waiter != self._next_waiter():
                    await self._condition.wait()
                self._waiters.remove(waiter)
                self._active[waiter.ticket] = waiter
                self._condition.notify_all()
                return waiter
            except BaseException:
                if waiter in self._waiters:
                    self._waiters.remove(waiter)
                    self._condition.notify_all()
                raise

    async def _leave(self, waiter: _Waiter) -> None:
        async with self._condition:
            if self._active.pop(waiter.ticket, None) is not None:
                self._last_owner = waiter.owner
                self._last_priority = waiter.priority
                self._condition.notify_all()

    def status(self) -> dict[str, object]:
        active_requests = sorted(self._active.values(), key=lambda item: item.ticket)
        active = active_requests[0] if active_requests else None
        waiting = sorted(self._waiters, key=lambda item: (item.priority, item.ticket))
        return {
            "active": active is not None,
            "active_owner": active.owner if active else "",
            "active_priority": active.priority if active else None,
            "active_count": len(active_requests),
            "max_concurrency": self._max_concurrency,
            "exclusive": any(item.exclusive for item in active_requests),
            "active_requests": [
                {"owner": item.owner, "priority": item.priority, "ticket": item.ticket,
                 "exclusive": item.exclusive}
                for item in active_requests
            ],
            "last_owner": self._last_owner,
            "last_priority": self._last_priority,
            "waiting": [
                {"owner": item.owner, "priority": item.priority, "ticket": item.ticket}
                for item in waiting
            ],
        }
