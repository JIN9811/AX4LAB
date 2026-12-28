"""Observation only. A turn owns its timing and public identifiers, never its prompts."""

from __future__ import annotations

import asyncio
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import monotonic

current = ContextVar("live_turn_activity", default=None)
_IDENTIFIER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,159}")


def _identifier(value):
    return value if isinstance(value, str) and _IDENTIFIER.fullmatch(value) else ""


class TurnTrace:
    """A bounded, process-local work list. Finish detaches inherited background tasks."""

    def __init__(self):
        self.started = monotonic()
        self.timestamp = datetime.now(UTC).isoformat()
        self.steps = []
        self.native = {}
        self.revision = 0
        self.closed = False
        self.omitted = 0

    def elapsed(self):
        return round((monotonic() - self.started) * 1000)

    @contextmanager
    def bind(self):
        token = current.set(self)
        try:
            yield
        finally:
            current.reset(token)

    def start(self, kind, name, *, owner="", parent="", identity="", provider=""):
        if self.closed:
            return
        if len(self.steps) >= 128:
            self.omitted += 1
            return
        item = dict(kind=kind, status="running", offset_ms=self.elapsed())
        for key, value in (("name", name), ("owner", owner), ("parent", parent),
                           ("id", identity), ("provider", provider)):
            if clean := _identifier(value):
                item[key] = clean
        self.steps.append(item)
        if item.get("id"):
            self.native[item["id"]] = item
        self.revision += 1
        return item

    def end(self, step, status):
        if self.closed or not step or step["status"] != "running":
            return
        step.update(status=status, elapsed_ms=self.elapsed() - step["offset_ms"])
        self.revision += 1

    def finish(self, status):
        for step in self.steps:
            self.end(step, "unconfirmed" if status == "answered" else status)
        self.closed = True
        self.native.clear()
        return self.snapshot()

    def snapshot(self):
        return {
            "started_at": self.timestamp,
            "elapsed_ms": self.elapsed(),
            "revision": self.revision,
            "steps": [dict(step) for step in self.steps],
            "omitted": self.omitted,
        }


@contextmanager
def observe_step(kind, name, **labels):
    trace = current.get()
    if trace is None or trace.closed:
        yield
        return
    step = trace.start(kind, name, **labels)
    try:
        yield
    except asyncio.CancelledError:
        trace.end(step, "cancelled")
        raise
    except BaseException:
        trace.end(step, "failed")
        raise
    else:
        trace.end(step, "completed")
