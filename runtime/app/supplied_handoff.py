"""Bind the proposed supplied workcell to the Design → Specimen review.

The controller still builds the real input after Design and runs its ordinary
device checks. A forecast is evidence only and never replaces the actual input.
"""
from copy import copy, deepcopy

from app import workcell_review as wc
from orchestrator.handoff_boundary import authorization_scope, review_revision
from orchestrator.handoff_projection import encoded, reference
from orchestrator.state import Mode, Stage


def _inputs(owner, state):
    meta = state.run_metadata
    if (owner._state is not state or state.mode != Mode.LIVE or state.loop_count != 0
            or (meta.get("planning_cycle_contract") or {}).get("total_cycles") != 1
            or meta.get("specimen_pipeline") or state.is_paused or state.stop_requested
            or state.safe_stop_requested or state.emergency_stop_requested
            or state.current_experiment_spec.get("existing_specimen") is not True):
        return None
    inputs = wc.run_inputs(owner)
    plan = inputs.get("schedule") or {}
    if (inputs.get("existing_specimen") is not True or inputs.get("pickup_sequence") != "staged_before_start"
            or plan.get("limit") != 1 or plan.get("width") != 1 or len(plan.get("routes", [])) != 1
            or not plan.get("removal") or not inputs.get("mtc_task") or not inputs.get("qm100t_trial")):
        return None
    return dict(workcell=inputs, scope=list(wc._scope(owner)), revision=review_revision(state),
                retry=state.retry_counters.get("specimen", 0))


def propose(owner, state, constraints):
    """Predict additions only, without granting the live state any permissions."""
    try:
        inputs = _inputs(owner, state)
        if not inputs or state.stage != Stage.DESIGN or constraints.get("existing_specimen") is not True:
            return None
        base = state.current_experiment_spec
        draft = copy(owner)
        draft._state = state.model_copy(deep=True)
        target = draft._planning_design_spec(deepcopy(base), deepcopy(constraints), 1)
        if not base.keys() < target.keys() or encoded(base) != encoded({k:target[k] for k in base}):
            return None
        # Keep the live scale session, trial profile and removal seal out of the
        # model request. The controller rebuilds these with each owner's normal checks.
        return dict(inputs=reference(inputs), scope=reference(dict(authorization_scope(state), specimen=target)),
                    fields=sorted(target.keys() - base.keys()))
    except (KeyError, TypeError, ValueError, AttributeError, RuntimeError, OSError):
        # The regular builder owns any error and the ordinary entry review.
        return None


def matches(owner, state, record):
    """Reuse only a consumed review of the exact inputs, never an agent-generated delta."""
    try:
        if state.stage != Stage.SPECIMEN or record.get("status") != "consumed":
            return False
        packet = record["payload"]
        decision, request = packet["decision"], packet["authorization_request"]
        reviewed = request["payload"]
        forecast = reviewed["supplied_input"]
        scope = packet["authorization_scope"]
        context = decision["scope"]["context"]
        incoming = state.run_metadata["orchestrator_incoming_handoff"]
        if (decision["status"] != "prepared" or decision["tool"] != "prepare_handoff"
                or decision["arguments"] != {"candidate": "specimen"} or request["candidate"] != "specimen"
                or reviewed["stage"] != "design" or reviewed["next_stage"] != "specimen"
                or context["checkpoint"] != incoming["key"] or context["request_payload"] != reference(reviewed)
                or encoded(context["authorization"]) != encoded(scope)
                or packet["supplied_input"] != forecast or forecast["inputs"] != reference(_inputs(owner, state))):
            return False
        return forecast["scope"] == reference(authorization_scope(state))
    except (KeyError, TypeError, ValueError, AttributeError, RuntimeError, OSError):
        return False
