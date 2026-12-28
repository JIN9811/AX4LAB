"""Metadata-only task inspection; never an execution or recovery authority."""

import asyncio
from pathlib import Path

from policies.guardian_recovery import RECOVERY_TOOLS

from .journal import TERMINAL, load_task_snapshots
from .tasks import _ID, HarnessCoordinator
from .metrics import project_counters


_IDENTIFIERS = ("task_id", "parent_task_id", "run_id", "module_id", "invocation_id",
                "input_revision", "graph_revision", "node_id", "name")
_STATES = TERMINAL | {"queued", "running", "waiting_for_children", "waiting_for_tool",
                      "waiting_for_input", "cancel_requested"}
_PREFIX = "execution.task."
_EVENTS = {_PREFIX + name for name in _STATES | {"message_queued", "message_received"}}


def is_task_identifier(value: object) -> bool:
    return type(value) is str and _ID.fullmatch(value) is not None


def project_task_metadata(record: object) -> dict:
    """Share the positive metadata allowlist across disk, events and the run view."""
    if not isinstance(record, dict):
        return {}
    out = project_counters(record)
    if type(record.get("schema_version")) is int and record["schema_version"] == 1:
        out["schema_version"] = 1
    for key in _IDENTIFIERS:
        value = record.get(key)
        if is_task_identifier(value) or (type(value) is str and not value and key in {"graph_revision", "node_id"}):
            out[key] = value
    for key in ("loop_index", "depth", "sequence", "native_sessions", "native_ms", "native_proposals", "native_errors",
                "native_worker_reuses", "native_recovery_attempts", "native_recoveries", "context_reuses"):
        value = record.get(key)
        if type(value) is int and value >= 0:
            out[key] = value
    recovery = record.get("guardian_recovery")
    if isinstance(recovery, dict):
        cause = recovery.get("cause")
        if (type(cause) is str and cause in RECOVERY_TOOLS
                and recovery.get("tool") == RECOVERY_TOOLS[cause]
                and recovery.get("outcome") in ("completed", "cancelled", "failed")):
            out["guardian_recovery"] = {key: recovery[key] for key in ("cause", "tool", "outcome")}
    owners = record.get("native_owners")
    if isinstance(owners, dict) and out.get("native_sessions"):
        counts = {k: v for k, v in owners.items() if is_task_identifier(k) and type(v) is int and v > 0}
        if sum(counts.values()) == out["native_sessions"]:
            out["native_owners"] = counts
    for key in ("parent_task_id", "sequence"):
        if key in record and record[key] is None:
            out[key] = None
    for key, values in (("status", _STATES | {"interrupted"}), ("event_type", _EVENTS),
                        ("journal_status", {"unconfirmed"})):
        value = record.get(key)
        if type(value) is str and value in values:
            out[key] = value
    return out


def task_event_type(event: dict) -> str:
    for field in ("type", "event_type"):
        value = event.get(field)
        if isinstance(value, str) and value.startswith(_PREFIX):
            return value
    return ""


def current_task_event_payload(event: dict, run_id: str) -> dict | None:
    if event.get("run_id", run_id) != run_id:
        return None  # Never overwrite an explicit, conflicting envelope identity.
    payload = project_task_metadata(event.get("payload"))
    if task_event_type(event) in _EVENTS and payload.get("run_id") == run_id:
        return payload
    return None


def task_event_message(payload: dict) -> str:
    return f"{payload.get('module_id', 'module')} {payload.get('node_id', 'graph')}: {payload.get('status', '')}"


async def project_run_tasks(run_id: str, *, coordinator: HarnessCoordinator | None,
                            journal_directory: Path) -> list[dict]:
    """Read a verified run's journal and overlay coordinator records on its event loop."""
    try:
        durable = await asyncio.to_thread(load_task_snapshots, journal_directory, run_id=run_id)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        # No disclosure or repair when a journal is invalid or inaccessible.
        durable = []
    live = coordinator.task_snapshots_for_run(run_id) if coordinator is not None else []
    merged = {}
    for source in (durable, live):
        for record in source:
            if record.get("run_id") != run_id:
                continue
            row = project_task_metadata(record)
            if "task_id" in row:
                merged[row["task_id"]] = row

    def order(record):
        sequence = record.get("sequence")
        return sequence is None, sequence or 0, record["task_id"]

    return sorted(merged.values(), key=order)
