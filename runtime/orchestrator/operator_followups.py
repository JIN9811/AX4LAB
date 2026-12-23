"""Identity and delivery rules for the existing per-run operator inbox."""

from copy import deepcopy

QUEUE_LIMIT = 50


def checkpoint(state):
    metadata = state.run_metadata
    key = metadata.get("orchestrator_pending_handoff") or metadata.get("orchestrator_waiting_entry")
    if not key:
        return ""
    # The dispatcher reserves a result before awaiting the supervisor. A
    # reservation is not a request for user input. Keep explicit refresh
    # holds and legacy entry markers without a checkpoint record addressable.
    refresh = metadata.get("orchestrator_observation_refresh") or {}
    if refresh.get("status") == "waiting" and refresh.get("held_checkpoint") == key:
        return key
    record = (metadata.get("orchestrator_checkpoints") or {}).get(key) or {}
    return "" if record.get("status") in ("prepared", "consumed") else key


def review_question(record):
    """Expose the question and its revision, not the archived result or owner authorizations."""
    wait = record.get("wait") or {}
    payload = record.get("payload") or {}
    decision = payload.get("decision") or {}
    fields = {
        "wait": (wait, ("condition", "decision_status")),
        "payload": (payload, ("stage", "next_stage")),
        "decision": (decision, ("status", "reason", "tool")),
    }
    question = {k: record[k] for k in ("status", "revision") if k in record}
    for name, (source, keys) in fields.items():
        if isinstance(source, dict):
            values = {k: source[k][:1200] for k in keys if isinstance(source.get(k), str)}
            if values:
                question[name] = values
    return question


def identity(state):
    return {
        "run_id": state.run_id,
        "experiment_id": state.experiment_id,
        "loop_id": state.loop_count,
        "mode": state.mode.value,
        "specimen_id": (state.current_experiment_spec or {}).get("specimen_id") or "",
    }


def changed(state, fields, prefix=""):
    # Old transcripts may omit an identity. Supplied identities must match the server.
    if not isinstance(fields, dict):
        return "invalid_identity"
    for key, value in identity(state).items():
        prior = fields.get(prefix + key)
        if prior is not None and prior != "" and (prior != value or type(prior) is not type(value)):
            return "changed_" + key
    return ""


def live_message_issue(state, fields, *, running, pending, session_id, current_session, expected_pending_id):
    """Check a tab's running-chat target before binding the session or interrupting automatic input."""
    if changed(state, fields, "live_"):
        return "The run or specimen changed. Refresh Live before replying."
    displayed = fields.get("live_pending_id")
    current = (pending or {}).get("pending_id") or ""
    if expected_pending_id is not None and expected_pending_id != current:
        return "Pending request changed. Review the current request before replying."
    # New clients send the displayed ID, including an empty string when there
    # was no question. An older unscoped message is not an expected approval.
    if "live_pending_id" in fields:
        if not session_id or session_id != current_session or fields.get("live_run_id") != state.run_id:
            return "The Live session changed. Refresh Live before replying."
        if displayed != current:
            return "Pending request changed. Review the current request before replying."
    if not current and (not running or state.stage.value in {"complete", "error"}):
        return "There is no active run or pending review to receive this follow-up."
    return ""


def accepts_note(scope):
    return bool(scope["running"] and not scope["pending"] and not scope.get("paused")
                and not any(scope["stop_flags"])
                and scope["stage"] not in {"idle", "error", "complete"})


def same_note_scope(before, now):
    """Only in-flight advice about a known specimen may follow an ordinary stage transition."""
    if not accepts_note(before) or not accepts_note(now):
        return False
    if before == now:
        return True
    specimen = before.get("specimen") or {}
    return bool(specimen.get("specimen_id") and before.get("experiment_id")
                and dict(before, stage=now["stage"]) == now)


def submission_issue(state, constraints):
    if changed(state, constraints, "live_"):
        return "The run or specimen changed. Refresh Live before submitting this follow-up."
    queue = state.run_metadata.get("operator_followup_queue", [])
    if not isinstance(queue, list) or len(queue) >= QUEUE_LIMIT:
        return "Operator inbox is full or unavailable. Earlier messages are preserved. Try again after the next review."
    return ""


def expiry(state, item):
    if not isinstance(item.get("message"), str) or not item["message"].strip():
        return "missing_message"
    mismatch = changed(state, item) or changed(state, item.get("run_context", {}))
    if mismatch:
        return mismatch
    if "review_checkpoint" in item and item["review_checkpoint"] != checkpoint(state):
        return "changed_checkpoint"
    return ""


def delivered(state):
    context = state.run_metadata.get("operator_followup_context", [])
    if not isinstance(context, list):
        return []
    return deepcopy(
        [
            row
            for row in context
            if isinstance(row, dict)
            and not changed(state, row)
            and not changed(state, row.get("run_context", {}))
            and row.get("status", "consumed") == "consumed"
        ][-QUEUE_LIMIT:]
    )


def collect(state, stage, phase, now):
    """Record the batch and its deduplication keys together before publishing events."""
    m = state.run_metadata
    queue = m.get("operator_followup_queue")
    if not queue or not isinstance(queue, list):
        return [], []
    history = m.get("operator_followups")
    history = history if isinstance(history, list) else []
    context = delivered(state)
    seen = {
        item["followup_id"]
        for item in history + context
        if isinstance(item, dict)
        and isinstance(item.get("followup_id"), str)
        and item.get("status") in {"consumed", "expired"}
    }
    pending, expired = [], []
    for item in queue:
        if not isinstance(item, dict) or (item.get("status") or "queued") != "queued":
            continue
        key = item.get("followup_id")
        if isinstance(key, str) and key:
            if key in seen:
                continue
            seen.add(key)
        row = deepcopy(item)
        issue = expiry(state, row)
        if issue:
            row.update(status="expired", expired_at=now, reason=issue)
            expired.append(row)
        else:
            row.update(
                status="consumed", consumed_at=now, consumed_stage=stage.value, consumed_phase=phase
            )
            pending.append(row)
        history.append(row)
    m["operator_followup_queue"] = []
    m["operator_followups"] = history[-200:]
    if pending or expired:
        m["latest_operator_followup"] = history[-1]
    if pending:
        from orchestrator.runtime_payload import compact_runtime_payload

        m["operator_followup_context"] = (
            context + [compact_runtime_payload(row) for row in pending]
        )[-QUEUE_LIMIT:]
        m["orchestrator_review_revision"] = int(m.get("orchestrator_review_revision", 0)) + 1
    return pending, expired
