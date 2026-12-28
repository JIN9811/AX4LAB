"""Per-attempt counters. No request content or fingerprints leave the active task."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import Counter
from time import monotonic_ns

from backends.tool_calling import NativeToolRequest

_NUMERIC = (
    "elapsed_ms",
    "queue_ms",
    "lease_wait_ms",
    "provider_calls",
    "provider_ms",
    "provider_errors",
    "usage_calls",
    "prompt_tokens",
    "completion_tokens",
    "compared_inputs",
    "repeated_inputs",
    "valid_proposals",
    "invalid_proposals",
)
_FAILURES = (
    "timeout",
    "connection",
    "provider",
    "invalid_proposal",
    "inputs_changed",
    "owner",
    "task",
)
_OUTCOMES = ("accepted", "deferred", "unsuccessful")


def project_counters(row):
    counters = {k: row[k] for k in _NUMERIC if type(row.get(k)) is int and row[k] >= 0}
    for field, allowed in (("failure_kind", _FAILURES), ("owner_result", _OUTCOMES)):
        if type(row.get(field)) is str and row[field] in allowed:
            counters[field] = row[field]
    return counters


class TaskMetrics:
    """Cumulative observations recorded alongside the existing lifecycle events."""

    def __init__(self):
        self.start = monotonic_ns()
        self.queued = None
        self.queue_ns = 0
        self.counters = Counter()
        self.failure = None
        self.outcome = None
        self._seen = set()

    def transition(self, status):
        now = monotonic_ns()
        if self.queued is not None:
            self.queue_ns += now - self.queued
        self.queued = now if status == "queued" else None
        self.counters["elapsed_ms"] = (now - self.start) // 1_000_000
        self.counters["queue_ms"] = self.queue_ns // 1_000_000

    def fields(self):
        data = dict(self.counters)
        if self.failure:
            data["failure_kind"] = self.failure
        if self.outcome:
            data["owner_result"] = self.outcome
        return data

    def owner_result(self, result):
        success = getattr(result, "success", None)
        if type(success) is not bool:
            return
        self.outcome = "accepted" if success else "unsuccessful"
        data = getattr(result, "data", None)
        decision = data.get("orchestration_decision") if isinstance(data, dict) else None
        if (
            not success
            and isinstance(decision, dict)
            and decision.get("status") in ("deferred", "review_required")
        ):
            self.outcome = "deferred"

    def proposal(self, valid):
        self.counters["valid_proposals" if valid else "invalid_proposals"] += 1
        if not valid:
            self.failure = "invalid_proposal"

    def _compare(self, kwargs):
        # Never compare a new observation as if it had been the same image.
        if kwargs.get("images") or kwargs.get("inverse_route_schema") is not None:
            return
        fields = {k: kwargs.get(k) for k in ("model", "system_prompt", "user_prompt", "metadata")}
        request = kwargs.get("tool_request")
        if request is not None:
            if type(request) is not NativeToolRequest:
                return
            fields["messages"] = []
            request.apply(fields)
        digest = hashlib.sha256(
            json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()
        ).digest()
        self.counters["compared_inputs"] += 1
        if digest in self._seen:
            self.counters["repeated_inputs"] += 1
        elif len(self._seen) < 128:
            self._seen.add(digest)

    def _usage(self, reply):
        raw = getattr(reply, "raw", None)
        if not isinstance(raw, dict) or raw.get("mock"):
            return
        usage = raw.get("usage") or raw
        if not isinstance(usage, dict):
            return
        sent = usage.get("prompt_tokens", usage.get("input_tokens", usage.get("prompt_eval_count")))
        received = usage.get(
            "completion_tokens", usage.get("output_tokens", usage.get("eval_count"))
        )
        if all(type(n) is int and n >= 0 for n in (sent, received)):
            self.counters.update(usage_calls=1, prompt_tokens=sent, completion_tokens=received)

    async def infer(self, invoke, kwargs):
        try:
            self._compare(kwargs)
        except (TypeError, ValueError, UnicodeError, AttributeError, RecursionError):
            # A provider can accept additional metadata outside the JSON subset.
            pass
        self.counters["provider_calls"] += 1
        start = monotonic_ns()
        try:
            reply = await invoke(**kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.counters["provider_errors"] += 1
            self.failure = error_kind(error, "provider")
            raise
        finally:
            self.counters["provider_ms"] += (monotonic_ns() - start) // 1_000_000
        self._usage(reply)
        return reply


def error_kind(error, default):
    if isinstance(error, TimeoutError) or type(error).__name__ in {
        "ReadTimeout",
        "ConnectTimeout",
        "PoolTimeout",
    }:
        return "timeout"
    if isinstance(error, ConnectionError) or type(error).__name__ in {
        "ConnectError",
        "NetworkError",
    }:
        return "connection"
    return default
