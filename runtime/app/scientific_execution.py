"""Bind the existing virtual approval to a confirmed, still-current measurement review."""
from app.live_lab_review import require_safe_handoff
from app.planning_recovery import ResearchRecoveryConflict, verify_measurement_confirmation
from app.planning_research_review import research_review, reviewed_constraints
from app.scientific_review import verify_displayed_plan
from orchestrator.approval_binding import fingerprint
from workspaces.design.profile_reference import profile_reference


def design_anchor(state, spec, compiled, inputs):
    from app.live_lab_review import registered_route
    from experiments.disconnected_lab.sea import supports_execution_objective

    if not supports_execution_objective(compiled.spec):
        return None
    # The ordinary measurement review acquires no workcell route until equipment preflight is selected.
    if not inputs or any(not item["readiness"]["evidence_refs"][0].startswith("owner-preflight:") for item in inputs.values()):
        return None
    receipt = spec["geometry_receipt"]
    geometry = receipt.get("identity") or {}
    return {"design":profile_reference(geometry), "specimen_id":geometry.get("specimen_id"),
            "run_id":geometry.get("run_id"), "experiment_id":geometry.get("experiment_id"),
            "stl_sha256":(receipt.get("artifacts", {}).get("stl") or {}).get("sha256"),
            "request_sha256":receipt.get("request_sha256"), "candidate_id":geometry.get("candidate_id"),
            "execution_cycle":(state.run_metadata.get("orchestrator_design_contract") or {}).get("cycle_index"),
            "route_sha256":fingerprint(registered_route().model_dump())}


def active_objective(owner):
    service = owner._deps.agent_context.tools.resource("objective.service")
    if service and service.store.load_binding(owner._state.run_id):
        from objectives.store import ObjectiveConflict
        try:
            compiled = service.compiled_for_run(owner._state.run_id)
        except ObjectiveConflict as exc:
            raise ValueError("The active objective needs reconciliation") from exc
        if "experimental_protocols" in compiled.spec.metadata:
            return compiled
    return None


def current_binding(owner, plan, readback, compiled):
    state = owner._state
    dialogue = getattr(owner, "_research_dialogue", None)
    pending = getattr(dialogue, "pending", None) or {}
    if pending.get("purpose") != "run_review":
        raise ValueError("Confirm the current scientific measurement review first")
    request = pending["request"]
    review = request["review"]
    measurement = review.get("measurement_plan") or {}
    key = measurement.get("sha256")
    if not key or measurement.get("status") != "ready_for_review" or review.get("confirmed_measurement_sha256") != key:
        raise ValueError("A confirmed, ready measurement plan is required")
    verify_displayed_plan(review)
    try:
        verify_measurement_confirmation(owner, pending)
    except ResearchRecoveryConflict as exc:
        raise ValueError("The persisted measurement decision changed or requires reconciliation") from exc
    agreed = request["agreed_inputs"]
    if (measurement["objective_hash"] != compiled.objective_hash or agreed["goal"] != plan["goal"]
            or (measurement["run_id"], measurement["specimen_id"]) != (plan["run_id"], plan["specimen_id"])
            or (state.experiment_id, state.active_session_id or state.run_id) != (plan.get("experiment_id"), plan.get("session_id"))):
        raise ValueError("The measurement decision belongs to another objective, goal or specimen")
    identity = research_review(owner, agreed, reviewed_constraints({}, agreed, dialogue.test_policy), include_route=False)
    if identity != review["identity"]:
        raise ValueError("The reviewed capabilities, objective, setup or route changed")
    require_safe_handoff(state, "specimen")
    if state.stop_requested or state.is_paused:
        raise ValueError("The run is stopped or paused; reconcile before virtual execution")
    if not plan.get("design") or "fem" in plan or not plan.get("sea"):
        raise ValueError("This execution binding requires the archived experimental SEA design and interval")
    contract = state.run_metadata.get("orchestrator_design_contract") or {}
    loop, cycle = measurement["cycle"], contract.get("cycle_index")
    if (type(loop) is not int or type(cycle) is not int or loop != state.loop_count
            or cycle != loop + 1 or cycle != plan["cycle"] or profile_reference(contract) != profile_reference(plan["design"])
            or plan["sea"]["objective_hash"] != compiled.objective_hash):
        raise ValueError("Planning loop, Design owner cycle or archived revision disagree")
    anchor = {"design":profile_reference(plan["design"]), "specimen_id":plan["specimen_id"],
              "run_id":plan["run_id"], "experiment_id":plan["experiment_id"], "candidate_id":plan["design"]["candidate_id"],
              "stl_sha256":plan["design"]["stl_sha256"], "request_sha256":plan["design"]["request_sha256"],
              "execution_cycle":cycle, "route_sha256":fingerprint(plan["route"])}
    if measurement.get("design_anchor") != anchor:
        raise ValueError("The confirmed design, owner cycle or virtual route differs from the execution review")
    spec = state.current_experiment_spec
    if any(agreed[k] != spec.get(k) for k in ("specimen_size_mm","material") if k in agreed):
        raise ValueError("The experimental setup differs from the archived specimen")
    from workspaces.design.engine import request_sha256
    if request_sha256(contract["geometry_request"]) != plan["design"]["request_sha256"]:
        raise ValueError("The Design owner request differs from the archived geometry")
    operations = {step["action"]:step["id"] for step in plan["route"]["steps"]}
    if not all(item["offer"]["operation"] in operations for item in measurement["requirements"].values()):
        raise ValueError("Required measurement operations are missing from the proposed route")
    if readback is None:
        raise ValueError("No recording-only owner readback is installed")
    readback(owner, measurement["requirements"])
    return {"measurement_sha256":key, "review_sha256":fingerprint(identity),
            "pending_id":pending["pending_id"], "planning_session_id":owner._planning_session_id,
            "objective_hash":compiled.objective_hash, "planning_loop_count":loop, "execution_cycle":cycle,
            "route_sha256":fingerprint(plan["route"]), "design_sha256":fingerprint(plan["design"])}


def eligibility(owner, plan, readback, *, submitting):
    compiled = active_objective(owner)
    previous = plan.get("measurement_approval")
    if compiled is None:
        pending = getattr(getattr(owner, "_research_dialogue", None), "pending", None) or {}
        if previous or pending.get("request", {}).get("review", {}).get("measurement_plan"):
            raise ValueError("The reviewed scientific objective is no longer active")
        return None
    if not submitting and not previous:
        raise ValueError("This route predates the scientific review. Review the current objective and route.")
    current = current_binding(owner, plan, readback, compiled)
    if not submitting and current != previous:
        raise ValueError("The scientific decision was superseded. Review the exact route again.")
    return current
