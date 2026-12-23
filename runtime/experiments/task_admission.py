"""Separate a declined console request from a robot run with an unknown outcome."""
from contextlib import contextmanager
from contextvars import ContextVar

from utils.utm_clear_cycle import current_clear, TASK_ID

_scope = ContextVar("declined_task_admission", default=None)


def declined(state, *, legacy=False):
    """Only trusted structured start results qualify. Never infer this from missing data."""
    m = state.run_metadata
    old = m.get("mtc_clear_execution") or {}
    receipt = old.get("receipt") or {}
    clear = current_clear(state) or {}
    failure = clear.get("task_failure") or {}
    if (old.get("robot_run_id") or receipt.get("robot_run_id") or receipt.get("id")
            or receipt.get("ok") is not False or not old.get("mtc_task")
            or old["mtc_task"] != state.current_experiment_spec.get("removal")
            or old["mtc_task"].get("target") != "physical" or old["mtc_task"].get("mode") != "planning"
            or not old.get("research") or old["research"] != (m.get("mtc_execution") or {}).get("research")
            or old.get("runtime_mode") != "live" or old.get("dry_run") is not False
            or old.get("confirm_live_execute") is not True or clear.get("task_id") != TASK_ID
            or clear.get("state") != "error" or clear.get("success") is not False
            or clear.get("removal_evidence") or old.get("status") != receipt.get("status")
            or any(receipt.get(k) != failure.get(k) for k in ("status", "failure_code", "message"))
            or any(k in receipt for k in ("node_states", "started_at", "finished_at", "utm_removal", "retry_of"))):
        return False
    if legacy and receipt["status"] == "UNKNOWN":
        # The v1 console checks its owner before allocating a run. This legacy
        # diagnostic is only a candidate for reconciliation against the journal,
        # original start events AND console history. A timeout is never eligible.
        from device_bridges.lerobot.saved_runs import _OWNER_UNAVAILABLE
        return (receipt.get("failure_code") == "MTC_STATUS_REVIEW_REQUIRED"
                and receipt.get("message") == "409: " + _OWNER_UNAVAILABLE)
    return (receipt.get("status") == "REFUSED" and receipt.get("not_dispatched") is True
            and receipt.get("admission") in {"preflight", "console_rejected"}
            and receipt.get("failure_code") in {"RS_PLANNING_NOT_READY", "RS_PLANNING_OWNER_UNAVAILABLE"}
            and failure.get("not_dispatched") is True and failure.get("admission") == receipt["admission"])


@contextmanager
def admitted(state):
    """Transient scope for the one reserved cell transaction, never a robot command."""
    item = state.run_metadata["removal_admission"]
    token = _scope.set((state, item))
    try:
        yield
    finally:
        _scope.reset(token)


def active(state):
    binding = _scope.get()
    if binding is None:
        return None
    owner, item = binding
    if owner is not state or item is not state.run_metadata.get("removal_admission"):
        raise ValueError("Removal owner changed")
    return item
