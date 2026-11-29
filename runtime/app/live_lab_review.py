"""Project the active archived specimen into the existing disconnected review contract."""
from app.planning_research_review import review_identity
from experiments.disconnected_lab.contracts import PREREQUISITES, Review, Route, Step
from policies.guardian_gate import guardian_gate
from workspaces.design.agent_inputs import resolve_agent_inputs
from workspaces.design.engine import request_sha256
from workspaces.design.profile_reference import profile_reference


def registered_route():
    def node(action):
        return action.replace(".", "-")
    return Route(steps=[Step(id=node(action), action=action, after=[node(parent)] if parent else [])
                        for action, parent in PREREQUISITES.items()])


def current_request(state):
    specimen = (state.current_experiment_spec or {}).get("specimen_id")
    if not specimen or not state.active_goal:
        raise ValueError("A current specimen with an archived final Design and a research goal is required.")
    return Review(goal=state.active_goal, specimen_id=specimen, route=registered_route(), use_planning_design=True)


def verify_selection(controller, plan):
    if plan["route"] != registered_route().model_dump() or "fem" in plan:
        raise ValueError("The virtual route changed. Reopen review.")
    return active_design_context(controller, plan)


def active_design_context(controller, plan):
    state = controller._state
    request = current_request(state)
    mission = state.run_metadata.get("mission_contract") or {}
    owner = state.run_metadata.get("orchestrator_design_contract") or {}
    if ((mission.get("goal"), mission.get("run_id"), mission.get("experiment_id")) !=
            (request.goal, state.run_id, state.experiment_id) or owner.get("cycle_index") != plan["cycle"]
            or profile_reference(owner) != profile_reference(plan["design"])):
        raise ValueError("The active research goal or Design cycle no longer matches the archived selection.")
    if ((state.run_id, state.experiment_id, state.active_session_id or state.run_id) !=
            (plan["run_id"], plan["experiment_id"], plan["session_id"])
            or (request.goal, request.specimen_id) != (plan["goal"], plan["specimen_id"])):
        raise ValueError("The active research goal, specimen or virtual route changed. Reopen review.")
    spec = state.current_experiment_spec
    receipt = spec.get("geometry_receipt") or {}
    identity = receipt.get("identity") or {}
    design = plan["design"]
    pin = profile_reference(design)
    if (not pin or profile_reference(spec) != pin or profile_reference(identity) != pin
            or (identity.get("run_id"), identity.get("experiment_id"), identity.get("specimen_id")) !=
               (plan["run_id"], plan["experiment_id"], plan["specimen_id"])
            or identity.get("candidate_id") != design["candidate_id"]
            or receipt.get("request_sha256") != design["request_sha256"]
            or (receipt.get("artifacts", {}).get("stl") or {}).get("sha256") != design["stl_sha256"]
            or receipt.get("final_geometry_valid") is not True):
        raise ValueError("The active Design differs from the archived revision or final STL.")
    active = resolve_agent_inputs(pin, memory_root=controller._paths.memory_root, require_saved_final=True)
    if request_sha256(active["geometry_request"]) != design["request_sha256"]:
        raise ValueError("The saved Design request differs from the archive.")
    require_safe_handoff(state, "specimen")
    return review_identity(controller, spec.get("constraints") or {})


def require_safe_handoff(state, stage):
    gate = guardian_gate(state=state, stage=stage, phase="pre")
    if (gate["decision"] not in {"allow", "allow_with_warning"} or state.safe_stop_requested
            or state.emergency_stop_requested or state.run_metadata.get("active_safety_sources")
            or any(record.get("source") == "guardian_gate" and record.get("status") == "pending"
                   for record in state.run_metadata.get("runtime_approvals", {}).values())):
        raise ValueError("An active safety hold prevents this virtual handoff.")
