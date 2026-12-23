"""A transient permit for a read-only recheck of an existing terminal result."""
from contextlib import contextmanager
from contextvars import ContextVar
from utils.utm_clear_cycle import matches

_permit = ContextVar("qm_terminal_review", default=None)


@contextmanager
def admitted(state, proof):
    token = _permit.set((state, proof))
    try:
        yield
    finally:
        _permit.reset(token)


def active(state):
    permit = _permit.get()
    if permit is None:
        return None
    owner, proof = permit
    m = owner.run_metadata
    review = m.get("qm_result_review") or {}
    if (owner is not state or not matches(owner, proof)
            or owner.current_experiment_spec.get("qm100t_trial") != proof["trial"]
            or m.get("equipment_explicit_restart") != proof["restart"]
            or m.get("utm_clear_execution") != proof["clear"]
            or review.get("status") != "submitted" or review.get("workflow") != proof["workflow"]
            or review.get("attempt_id") != proof["attempt_id"]
            or owner.is_paused or owner.stop_requested or owner.safe_stop_requested or owner.emergency_stop_requested):
        raise ValueError("Terminal review no longer current")
    return proof


def restrict_tool(state, tool, payload):
    proof = active(state)
    if proof and (tool not in {"equipment.pyautogui.screenshot", "equipment.pyautogui.request_log"}
            or payload.get("workflow_execution_id") != proof["workflow"]
            or payload.get("run_id") != proof["run_id"] or payload.get("specimen_id") != proof["specimen_id"]
            or payload.get("bridge_id", proof["worker"]) != proof["worker"]):
        raise ValueError("Outside read-only QM result review")


def release_unissued_handoff(state, data):
    """Consume a missing-input hold only while merging its approved recheck."""
    from copy import deepcopy
    from utils.utm_clear_cycle import TASK_ID, scope

    proof = active(state)
    if not proof or proof["restart"] is not None:
        return False
    m = state.run_metadata
    old = proof["clear"]
    report = (data.get("equipment_report") or {}).get("llm_workflow_review") or {}
    if (old != dict(**scope(state), session_id=old.get("session_id"), task_id=TASK_ID,
                    state="error", success=False, failure_code="UTM_CLEAR_HANDOFF_PREREQUISITES_MISSING")
            or not old.get("session_id") or report.get("accepted") is not True
            or data.get("equipment_workflow_execution_id") != proof["workflow"]
            or report.get("execution_id") != proof["workflow"]
            or (data.get("raw_data_export") or {}).get("sha256") != proof["csv_sha256"]
            or m.get("mtc_clear_execution") or m.get("fixture_release")
            or any(row.get("task_id") == TASK_ID or row.get("session_id") == old["session_id"]
                   for row in m.get("manipulation_skill_attempts", {}).values())):
        return False
    m["qm_result_review"]["prior_clearance"] = deepcopy(old)
    return True
