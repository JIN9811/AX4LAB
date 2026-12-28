"""Read-only run evaluation from the latest task receipts. No model or device calls."""

import re
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import median

from .journal import TERMINAL

_FINAL = TERMINAL | {"interrupted"}


def recorded_runs(root):
    """List run identifiers only. Loading the picker never reads journal contents."""
    runs = []
    root = Path(root)
    if not root.is_dir():
        return runs
    for directory in root.iterdir():
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,191}", directory.name)
            or directory.is_symlink()
        ):
            continue
        journal = directory / "harness"
        if not journal.is_symlink() and journal.is_dir():
            runs.append(directory.name)
    return sorted(runs, reverse=True)


def _rollup(tasks):
    status = Counter()
    outcomes = Counter()
    reasons = Counter()
    counters = Counter()
    timings = []
    delegates = Counter()
    for row in tasks:
        status[row["status"]] += 1
        for key, value in row.items():
            if type(value) is int:
                counters[key] += value
        if row.get("failure_kind"):
            reasons[row["failure_kind"]] += 1
        if row.get("owner_result") and row["status"] == "completed":
            outcomes[row["owner_result"]] += 1
        if row["status"] in TERMINAL and "elapsed_ms" in row and not row.get("parent_task_id"):
            timings.append(row["elapsed_ms"])
        for owner, count in row.get("native_owners", {}).items():
            if owner != row["module_id"]:
                delegates[owner] += count
    timings.sort()
    timed = "elapsed_ms" in counters
    reported = counters["usage_calls"]
    calls = counters.get("provider_calls")
    return {
        "tasks": len(tasks),
        "completed": status["completed"],
        "pending": sum(n for k, n in status.items() if k not in _FINAL),
        "failed": status["failed"],
        "cancelled": status["cancelled"],
        "interrupted": status["interrupted"],
        "owner_results": dict(outcomes),
        "valid_proposals": counters["valid_proposals"],
        "invalid_proposals": counters["invalid_proposals"],
        "issues": dict(reasons),
        "recoveries": counters["native_recoveries"],
        "recovery_attempts": counters["native_recovery_attempts"],
        "native_sessions": counters["native_sessions"],
        "native_errors": counters["native_errors"],
        "native_ms": counters["native_ms"],
        "worker_reuses": counters["native_worker_reuses"],
        "delegated_sessions": dict(delegates),
        "timed_roots": len(timings),
        "p50_ms": median(timings) if timings else None,
        "p95_ms": timings[ceil(len(timings) * 0.95) - 1] if timings else None,
        "queue_ms": counters["queue_ms"] if timed else None,
        "lease_wait_ms": counters.get("lease_wait_ms"),
        "provider_ms": counters.get("provider_ms"),
        "provider_calls": calls,
        "provider_errors": counters["provider_errors"],
        "compared_inputs": counters["compared_inputs"],
        "repeated_inputs": counters["repeated_inputs"],
        "usage_calls": reported,
        "prompt_tokens": counters["prompt_tokens"] if reported else None,
        "completion_tokens": counters["completion_tokens"] if reported else None,
    }


def evaluate_run(run_id, snapshots, *, cycle=None):
    """Attribute costs to the enclosing module. Counters already include all task resumes."""
    grouped = defaultdict(list)
    selected = []
    for task in snapshots:
        if task.get("run_id") != run_id or not task.get("module_id") or not task.get("status"):
            continue
        if cycle is not None and task.get("loop_index") != cycle - 1:
            continue
        grouped[task["module_id"]].append(task)
        selected.append(task)
    modules = [dict(module_id=owner, **_rollup(rows)) for owner, rows in grouped.items()]
    modules.sort(key=lambda m: (-m["native_ms"], -(m["provider_ms"] or 0), m["module_id"]))
    return {
        "schema": "ax4lab.agent_evaluation.v1",
        "run_id": run_id,
        "cycle": cycle,
        "cycles": sorted(
            {
                t["loop_index"] + 1
                for t in snapshots
                if t.get("run_id") == run_id and "loop_index" in t
            }
        ),
        "totals": _rollup(selected),
        "agents": modules,
    }
