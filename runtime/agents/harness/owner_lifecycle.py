"""In-process graph admission. No model binding, stage transition or device control."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path
import secrets

from .tasks import TaskScope


_KEY = secrets.token_bytes(32)
_OWNER_METADATA = {
    "design": ("orchestrator_design_contract", "bo_recommended_constraints", "next_design_request"),
    "specimen": ("design_handoff_packet", "design_report"),
    "vision": ("specimen_result", "vision_operator_intervention"),
    "manipulation": ("specimen_result", "vision_result"),
    "equipment": ("robot_task_result", "equipment_workflow"),
    "analysis": ("equipment_result", "utm_result"),
    "knowledge": ("guardian_decision", "incident_records"),
    "bo": ("knowledge", "objective_binding"),
    "guardian": ("guardian_gates", "incident_records"),
    "orchestrator": ("orchestrator_pending_handoff", "orchestrator_stage_entry_key"),
}


def _admission_revision(owner, state):
    """Only used across the admission queue; the owner can legitimately change inputs next."""
    metadata = getattr(state, "run_metadata", {})
    values = [getattr(state, field, None) for field in (
        "active_goal", "current_experiment_spec", "current_experiment_objective",
        "stop_requested", "safe_stop_requested", "emergency_stop_requested")]
    if owner in {"vision", "manipulation", "equipment", "analysis", "guardian"}:
        values.append(getattr(state, "latest_observations", None))
    if owner in {"knowledge", "bo", "guardian"}:
        values.append(getattr(state, "latest_analysis", None))
    if owner == "equipment":
        from agents.equipment.workflow import _incoming_evidence
        values.append(_incoming_evidence(state))
    values.extend(metadata.get(field) for field in (*_OWNER_METADATA.get(owner, ()),
                                                    f"{owner}_decision_settings"))
    # Never export raw/private state or a guessable digest of it.
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.digest(_KEY, raw, hashlib.sha256).hex()


async def run_owner_invocation(compiled, state, ctx, runner, *, invocation, emit, verify_admission=None):
    pool = getattr(ctx, "harness_coordinator", None)
    root = getattr(ctx, "artifact_run_root", None)
    binding_for = getattr(ctx, "owner_task_binding", None)
    if pool is None or not root or not callable(binding_for):
        return await runner(lambda: None)
    owner = compiled.module_id
    binding = binding_for(owner)
    if binding is None:
        return await runner(lambda: None)
    expected_binding = deepcopy(binding)
    revision = _admission_revision(owner, state)
    scope = TaskScope(**invocation, module_id=owner, graph_revision=compiled.revision,
                      input_revision=revision)
    journal = Path(root).absolute() / scope.run_id / "harness"
    current = getattr(ctx, "owner_current_state", None)
    is_current = getattr(ctx, "owner_state_is_current", None)
    def coordinates():
        return (getattr(state, "experiment_id", None), getattr(state, "mode", None),
                getattr(state, "stage", None), getattr(state, "active_session_id", None))
    expected = coordinates()

    def verify():
        if ((state.run_id, state.loop_count) != (scope.run_id, scope.loop_index)
                or coordinates() != expected or current and current() is not state
                or is_current and not is_current(state)):
            raise ValueError("Owner invocation state or cycle changed")

    async def execute(task):
        def checkpoint():
            task._check_owner()
            task._verify_inputs()
        task._scope_checkpoint = verify
        checkpoint()
        if binding_for(owner) != expected_binding or _admission_revision(owner, state) != revision:
            raise ValueError("Owner invocation inputs or module binding changed before admission")
        if verify_admission is not None:
            verify_admission()
        outcome = await runner(checkpoint)
        checkpoint()
        return outcome

    def project(record):
        return emit({"type": record["event_type"], "payload": record})

    verify()
    with pool.claim_owner_state(state):
        return await pool.run_owner(scope, execute, journal=journal, emit=project if emit else None)
