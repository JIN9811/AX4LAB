"""Run-scoped scheduling for independent owner calls and graph dependencies."""

import asyncio
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from time import monotonic

from backends.llm_lease import scheduled_inference


class AgentScheduler:
    """Hold a model slot only during inference. Track and drain dependent tasks."""

    def __init__(self, report, *, adaptive=False):
        self.report = report
        self.adaptive = adaptive
        self.active = set()

    def resources(self):
        if not self.adaptive:
            return {}
        from utils.workcell_capacity import capacity
        self.report["capacity"] = capacity()
        return self.report["capacity"]

    @contextmanager
    def stage(self, name, ordinal, *, background=False):
        if self.report is None:
            yield
            return
        record = {
            "stage": name,
            "ordinal": ordinal,
            "start": datetime.now(UTC).isoformat(),
            "status": "running",
            "calls": 0,
            "lease_wait_s": 0.0,
            "lease_held_s": 0.0,
        }
        if background and self.resources().get("conserve"):
            record["conserve"] = True
        self.report["agents"].append(record)
        start = monotonic()
        try:
            with scheduled_inference(record, background=background):
                yield
            record["status"] = "completed"
        except asyncio.CancelledError:
            record["status"] = "cancelled"
            raise
        except Exception:
            record["status"] = "failed"
            raise
        finally:
            record.update(
                end=datetime.now(UTC).isoformat(), elapsed_s=round(monotonic() - start, 4)
            )

    def start(self, name, ordinal, work: Callable, *, background=False):
        async def execute():
            with self.stage(name, ordinal, background=background):
                return await work()

        task = asyncio.create_task(execute(), name=f"workcell-{ordinal}-{name}")
        self.active.add(task)
        return task

    async def join(self, task):
        try:
            return await task
        finally:
            self.active.discard(task)

    async def close(self):
        for task in self.active:
            task.cancel()
        await asyncio.gather(*self.active, return_exceptions=True)
        self.active.clear()
