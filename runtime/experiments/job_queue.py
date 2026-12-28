"""
File purpose:
- Provide lightweight per-device FIFO execution metadata for tool calls.

Key classes/functions:
- DeviceJobQueue

Inputs/outputs:
- Input: device name, tool handler, payload
- Output: original tool result decorated with job/session/experiment IDs

Modification guide:
- Safe places to edit: history size, metadata fields
- Risky places to edit: synchronous lock behavior around live hardware tools
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from utils.ids import make_experiment_id

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class _DeviceQueueState:
    turn: threading.Condition = field(default_factory=threading.Condition)
    pending: deque[tuple[int, str]] = field(default_factory=deque)
    counter: int = 0
    active_job_id: str | None = None
    history: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=100))


class DeviceJobQueue:
    """Synchronous per-device FIFO wrapper for hardware-facing tool handlers."""

    def __init__(self) -> None:
        self._states: dict[str, _DeviceQueueState] = defaultdict(_DeviceQueueState)
        self._global_lock = threading.Lock()

    @staticmethod
    def _clean(value: Any, default: str) -> str:
        text = str(value or "").strip()
        return text or default

    def _device(self, device: str) -> _DeviceQueueState:
        with self._global_lock:
            return self._states[device]

    def restore_after_job(self, device: str, job_id: str) -> None:
        """Advance the counter past a previously issued receipt after process recovery."""
        prefix = f"job-{device.replace(':', '-')}-"
        number = job_id.removeprefix(prefix)
        if (not number.isascii() or not number.isdecimal() or int(number) == 0
                or job_id != f"{prefix}{int(number):04d}"):
            raise ValueError("Unexpected predecessor job ID")
        state = self._device(device)
        with state.turn:
            state.counter = max(state.counter, int(number))

    def submit_sync(
        self,
        *,
        device: str,
        tool_name: str,
        handler: ToolHandler,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Run one device job under that device lock and decorate the result."""
        normalized = dict(payload or {})
        experiment_id = self._clean(normalized.get("experiment_id"), make_experiment_id())
        session_id = self._clean(
            normalized.get("session_id") or normalized.get("run_id"),
            f"session-{experiment_id}",
        )
        state = self._device(device)
        # Ticket allocation and enqueue are one operation. A mutex alone can
        # let a later submitter jump ahead of an already waiting device job.
        with state.turn:
            queued_at = _now_iso()
            queue_started = time.monotonic()
            state.counter += 1
            job_id = self._clean(normalized.get("job_id"), f"job-{device.replace(':', '-')}-{state.counter:04d}")
            normalized.update(experiment_id=experiment_id, session_id=session_id, job_id=job_id)
            ticket = (state.counter, job_id)
            state.pending.append(ticket)
            try:
                state.turn.wait_for(lambda: state.active_job_id is None and state.pending[0] == ticket)
            except BaseException:
                state.pending.remove(ticket)
                state.turn.notify_all()
                raise
            state.pending.popleft()
            wait_sec = round(time.monotonic() - queue_started, 6)
            started_at = _now_iso()
            state.active_job_id = job_id
            base_job = {
                "job_id": job_id,
                "device": device,
                "tool": tool_name,
                "experiment_id": experiment_id,
                "session_id": session_id,
                "queued_at": queued_at,
                "started_at": started_at,
                "queue_wait_sec": wait_sec,
                "status": "running",
            }
            state.history.append(dict(base_job))
        # No queue lock is held during I/O, including when the tool reads queue status.
        finished = None
        try:
            result = handler(normalized)
            if not isinstance(result, dict):
                result = {"ok": False, "status": "invalid_tool_result", "raw_result": result}
            ok = bool(result.get("ok", True))
            status = str(result.get("status") or ("ok" if ok else "failed"))
            finished = {**base_job, "finished_at": _now_iso(), "status": status, "ok": ok}
            decorated = dict(result)
            decorated.setdefault("experiment_id", experiment_id)
            decorated.setdefault("session_id", session_id)
            decorated["job_id"] = job_id
            decorated["job"] = finished
            return decorated
        except Exception as exc:
            finished = {
                **base_job,
                "finished_at": _now_iso(),
                "status": "error",
                "ok": False,
                "error": str(exc),
            }
            raise
        finally:
            with state.turn:
                if finished is not None:
                    state.history.append(dict(finished))
                state.active_job_id = None
                state.turn.notify_all()

    def status(self) -> dict[str, Any]:
        """Expose active and queued jobs without blocking on device I/O."""
        devices = {}
        with self._global_lock:
            states = list(self._states.items())
        for device, state in states:
            with state.turn:
                devices[device] = {
                    "active_job_id": state.active_job_id,
                    "submitted_count": state.counter,
                    "waiting_count": len(state.pending),
                    "waiting_job_ids": [job_id for _, job_id in state.pending],
                    "history": [dict(row) for row in state.history],
                }
        return {"ok": True, "tool": "experiment.queue.status", "devices": devices}
