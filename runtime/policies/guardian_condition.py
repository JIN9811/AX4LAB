"""Identity and retention rules for Guardian evaluations and their audit projections."""
from datetime import datetime, timezone
import hashlib
import json

from orchestrator.approval_binding import fingerprint


def payload_revision(payload):
    digest = hashlib.sha256()
    try:
        for chunk in json.JSONEncoder(sort_keys=True, separators=(",", ":"), allow_nan=False).iterencode(payload):
            digest.update(chunk.encode())
    except (ValueError, TypeError, RecursionError):
        return None
    return digest.hexdigest()


def condition_id(gate):
    audit = gate.get("audit_log") or {}
    attempt = audit.get("agent_attempt") or {}
    return fingerprint([
        *(gate.get(key) for key in ("run_id", "experiment_id", "loop_id", "stage", "phase", "agent", "tool", "action")),
        audit.get("specimen_id") or attempt.get("specimen_id"), attempt.get("work_id"), audit.get("check_scope"),
    ])


def revision(gate):
    audit = gate.get("audit_log") or {}
    contract = gate.get("guardian_contract") or {}
    return fingerprint([
        condition_id(gate), audit.get("input_revision"), *(gate.get(key) for key in ("decision", "reason_code", "risk_score", "risk_vector",
            "ok_for_next_stage", "ok_for_bo", "alarms", "modified_payload_patch")),
        *(audit.get(key) for key in ("agent_attempt", "agent_completion", "clearance_completion", "preprint_validation")),
        contract.get("confidence"), contract.get("artifact_refs"),
        [ref for ref in contract.get("provenance_refs") or [] if ref != gate.get("gate_id")],
    ])


def evaluated_at(gate):
    try:
        timestamp = datetime.fromisoformat(gate["created_at"])
        return timestamp.astimezone(timezone.utc) if timestamp.tzinfo else None
    except (TypeError, ValueError, KeyError):
        return None


def belongs_to_run(state, row):
    """Exclude records belonging to other runs, retaining legacy unscoped records."""
    return isinstance(row, dict) and all(
        not row.get(key) or row[key] == getattr(state, key, None)
        for key in ("run_id", "experiment_id")
    )


def guardian_review_hold(state, binding_for_stage=None, *, stage=None):
    """Return an unresolved interrupt, including consent without a fresh policy pass."""
    metadata = getattr(state, "run_metadata", None) or {}
    stage = stage or getattr(state, "stage", None)
    for item in (metadata.get("runtime_approvals") or {}).values():
        if not isinstance(item, dict) or item.get("source") != "guardian_gate":
            continue
        gate = item.get("guardian_gate") or {}
        if not belongs_to_run(state, gate) or not belongs_to_run(state, item):
            continue
        if gate.get("loop_id", item.get("loop_id", state.loop_count)) != state.loop_count:
            continue
        if item.get("status") != "approved":
            return item
        if item.get("stage") != stage.value:
            continue
        binding = item.get("binding")
        if not binding or (binding_for_stage and binding != binding_for_stage(stage)):
            return item
        resolved = evaluated_at({"created_at": item.get("resolved_at")})
        candidates = (row for row in metadata.get("guardian_gates") or [] if isinstance(row, dict)
                      and condition_id(row) == item.get("condition_id") and evaluated_at(row))
        current = max(candidates, key=evaluated_at, default=None)
        if (not resolved or not current or evaluated_at(current) <= resolved
                or (current.get("audit_log") or {}).get("reviewed_route_digest") != fingerprint(binding)
                or current.get("decision") != "allow" or current.get("ok_for_next_stage") is not True):
            return item
    return None


def open_blocker(gate):
    audit = gate.get("audit_log") or {}
    return (gate.get("decision") in {"block", "safe_stop"}
            and not (audit.get("lifecycle") == "resolved" and audit.get("resolved_by")))


def open_incident(incident):
    return (str(incident.get("status") or "open").lower() not in {"resolved", "closed", "dismissed"}
            and (str(incident.get("severity") or incident.get("risk_class") or "").lower()
                 in {"critical", "blocking", "hardware", "robot", "equipment"} or bool(incident.get("reason_code"))))


def trim_recent(records, limit, protected):
    """The display budget applies to history; an unresolved hold survives at any age."""
    excess = len(records) - limit
    if excess <= 0:
        return
    retained = []
    for row in records:
        if excess and not (isinstance(row, dict) and protected(row)):
            excess -= 1
        else:
            retained.append(row)
    records[:] = retained


def recovery_inputs(state):
    metadata = state.run_metadata
    return fingerprint([
        state.run_id, state.experiment_id, state.loop_count, state.stage.value,
        state.mode.value, state.active_session_id, state.active_goal,
        state.current_experiment_spec, state.current_experiment_objective,
        metadata.get("runtime_graph"), metadata.get("module_approval_route"),
        metadata.get("experimental_setup_snapshot"), metadata.get("guardian_recovery_wait"),
        metadata.get("_planning_resume_context"),
        sorted((key, value.get("approval_id"), value.get("status"), value.get("revision"), value.get("binding"))
               for key, value in (metadata.get("runtime_approvals") or {}).items() if isinstance(value, dict)),
    ])


def can_reobserve_print(state, recovery, row):
    """Only repeat the status query for an identified, already published job."""
    from experiments.transfer_mass import job_id

    job = job_id(row["packet"])
    return bool(
        job and recovery.get("reason") == "printer_observation_lost"
        and recovery.get("status") == "ready" and recovery.get("task_id") == job
        and recovery.get("run_id") == state.run_id and recovery.get("loop_id") == row["n"] - 1
        and recovery.get("specimen_id") == row["spec"]["specimen_id"]
        and not guardian_review_hold(state)
        and not any(open_blocker(g) and belongs_to_run(state, g)
                    for g in state.run_metadata.get("guardian_gates", ()))
    )
