"""Refresh an ORC review after its separately approved, one-run Lower Bed setting."""
from copy import deepcopy
from dataclasses import dataclass
from uuid import uuid4

from app import planning_printer, planning_trial
from app.planning_research_review import research_review, reviewed_constraints
from orchestrator.state import Mode, Stage

GROUP = "printer.autoejection"
KEY = "settings." + GROUP
LOWER = {"post_print_action": "lower_bed"}


@dataclass(frozen=True)
class Pending:
    session: str
    run: str
    printer: str
    pending: dict
    revision: int


def _current(c):
    s = c._state
    d = getattr(c, "_research_dialogue", None)
    if (not d or not d.pending or d.test_policy or d.test_bo_defaults
            or d.session_id != c._planning_session_id or s.mode != Mode.LIVE
            or s.stage not in (Stage.IDLE, Stage.COMPLETE) or s.is_paused
            or c._planning_request_lock.locked() or c._planning_handoff_active()
            or c._run_starting or c._admitting_execution or (c._run_task and not c._run_task.done())
            or any(getattr(s, k, False) for k in ("stop_requested","safe_stop_requested","emergency_stop_requested"))):
        return None
    p = c._planning_pending_request()
    if not p or p != d.pending or p.get("kind") != "conversation" or p.get("purpose") != "run_review":
        return None
    request = p["request"]
    agreed = request.get("agreed_inputs") or {}
    keys = {"review", "agreed_inputs"}
    # Loaded drafts carry their source ID through the normal review. It is
    # provenance only and grants no setting or workcell consent.
    if isinstance(request.get("saved_setup_id"), str) and request["saved_setup_id"]:
        keys.add("saved_setup_id")
    if "supplied_schedule" in request and agreed.get("existing_specimen") is True:
        keys.add("supplied_schedule")
    if set(request) != keys or "measurement_plan" in request["review"]:
        return None
    if agreed.get("existing_specimen") is True:
        # Named equipment and trial values are proposals. Any new approval still
        # belongs to the separate workcell review and must be renewed below.
        if set(agreed).difference({planning_printer.KEY, planning_trial.KEY}) != {
                "goal", "existing_specimen", "specimen_size_mm"}:
            return None
    elif (not agreed.get("goal") or not any(agreed.get(k) for k in (
            "geometry_type", "geometry_request", "design_profile_id", "specimen_series"))
            or request["review"].get("settings", {}).get("start_print_on_dispatch") is not True):
        return None
    return p


def _render(c, p):
    inputs = p["request"]["agreed_inputs"]
    return research_review(c, inputs, reviewed_constraints({}, inputs, {}), include_route=True)


def capture(c, preview, revision):
    """Retain just an unconsumed, still-current review. No user confirmation is copied."""
    if (preview.scope != "next_run" or preview.group != GROUP
            or preview.patch != LOWER or preview.changes != LOWER):
        return None
    p = _current(c)
    if p:
        choice = p["request"]["agreed_inputs"].get(planning_printer.KEY) or {}
        if not isinstance(choice, dict) or choice.get("profile_id", preview.before.target) != preview.before.target:
            return None
    if (not p or p["request"]["review"]["identity"]["setup_revision"] != revision
            or c._setup_store().revision() != revision or _render(c, p) != p["request"]["review"]):
        return None
    return Pending(c._planning_session_id, c._state.run_id, preview.before.target, deepcopy(p), revision)


def refresh(c, held, result):
    """Only the Setup revision may change. Workcell and execution need the new pending ID."""
    if (not held or result.get("status") != "pending" or not result.get("proposal_id")
            or result["revision"] <= held.revision or held.session != c._planning_session_id
            or held.run != c._state.run_id or _current(c) != held.pending):
        return False
    store = c._setup_store()
    snapshot = store.snapshot()
    if snapshot["revision"] != result["revision"]:
        return False
    rows = [b for b in snapshot["blocks"] if b["topic_key"] == KEY]
    if len(rows) != 1:
        return False
    row = rows[0]
    value = (row.get("confirmed_values") or {}).get(KEY) or {}
    if (row.get("agreement_status") != "confirmed"
            or row.get("confirmed_proposal_id") != result["proposal_id"]
            or value.get("session_id") != held.session or value.get("target") != held.printer
            or value.get("values") != LOWER):
        return False
    fresh = deepcopy(held.pending)
    fresh["request"]["review"]["identity"]["setup_revision"] = result["revision"]
    if _render(c, fresh) != fresh["request"]["review"] or store.revision() != result["revision"]:
        return False
    fresh["pending_id"] = str(uuid4())
    c._workcell_review = (None, 0, {})
    c._research_dialogue.pending = fresh
    if getattr(c, "_restored_research_pending_id", None) == held.pending["pending_id"]:
        c._restored_research_pending_id = fresh["pending_id"]
    return True
