"""Admit one reviewed synthetic source into its originating SEA study."""
from typing import Literal

from pydantic import Field, ValidationError

from app.design_publication import required_publication
from app.live_lab_review import active_design_context, require_safe_handoff
from app.run_recovery import run_directory
from app.sea_history import checkpoint, continuation_key, profile_for, restore_history
from experiments.disconnected_lab import cycle
from experiments.disconnected_lab.contracts import is_fem_result_route
from experiments.disconnected_lab.sea_study import PARAMETER, Sha256, rank_candidates
from experiments.multi_fidelity_strategy import Contract
from orchestrator.state import Mode
from tools.repository_layout.sandbox import require_boundary
from workspaces.design.engine import request_sha256
from workspaces.design.profiles import Store, review_pending


class Followup(Contract):
    schema_id: Literal["ax4lab.sea_followup.v1"] = Field(alias="schema")
    proposal_sha256: Sha256
    route_digest: Sha256
    recover_next: bool = Field(default=False, strict=True)


def reviewed_profile(owner, plan, *, store=None, check_history=True):
    state = owner._state
    require_safe_handoff(state, "bo")
    specimen = plan["specimen_id"]
    design = plan["design"]
    key = plan["sea_proposal_sha256"]
    if state.mode != Mode.TEST:
        raise ValueError("Follow-up requires test mode")
    if not design.get("publication_sha256") or required_publication(state, specimen) != design["publication_sha256"]:
        raise ValueError("Follow-up requires an acknowledged Design publication")
    if active_design_context(owner, plan) != plan.get("live_context"):
        raise ValueError("The reviewed graph or setup changed")
    if store is None:
        store = Store(owner._paths.memory_root / "design_workspace").data
    profile = profile_for(store, key)
    profile_id = profile["id"]
    origin = profile.get("sea_proposal", {})
    source = origin.get("source")
    if (profile_id != design["design_profile_id"]
            or not (origin.get("study_options") or origin.get("parent_proposal_sha256")) or origin.get("provenance") != "synthetic"
            or origin.get("target_source") != "utm" or origin.get("parameter") != PARAMETER
            or review_pending(profile) or profile["revision"] != design["design_profile_revision"]
            or request_sha256(profile["request"]) != design["request_sha256"] or origin["request_sha256"] != design["request_sha256"]
            or origin["objective_hash"] != plan["sea"]["objective_hash"] or source not in {"fem", "utm"}
            or is_fem_result_route(plan["route"]) != (source == "fem") or ("fem" in plan) != (source == "fem")):
        raise ValueError("The source, reviewed profile, proposal, objective or archived revision changed")
    if check_history and origin.get("parent_proposal_sha256"):
        restore_history(store, profile, objective_service(owner), memory_root=owner._paths.memory_root)
    return profile


def objective_service(owner):
    service = owner._deps.agent_context.tools.resource("objective.service")
    if service is None or service.store.run_root != owner._deps.run_root:
        raise ValueError("The active test objective store is unavailable")
    return service


def select_continuation(owner, workspace, key):
    """Resolve a selection from the current run's committed receipt after a UI reload."""
    require_boundary()
    run = run_directory(owner._deps.run_root, owner._state.run_id)
    path = checkpoint(run)
    with cycle.access(path.parent):
        state = cycle.read(path)
        store = workspace.store.data
        parent = reviewed_profile(owner, state["plan"], store=store, check_history=False)
        saved = parent.get("sea_observation") or {}
        if (saved.get("next") or {}).get("proposal_sha256") != key:
            raise ValueError("Select the next proposal from this approved run")
        service = objective_service(owner)
        history = restore_history(store, parent, service, memory_root=owner._paths.memory_root)
        verified_key, choice = history.verify_saved_step(service, run, state, parent)
        if key != verified_key:
            raise ValueError("The continuation proposal changed")
        width = choice[PARAMETER]
        candidate = history.candidates[history.study.candidate_spoke_thickness_mm.index(width)]
        lineage = {"proposal_sha256": key, "root_proposal_sha256": history.root_key,
                   "parent_proposal_sha256": parent["sea_proposal"]["proposal_sha256"],
                   "objective_hash": history.study.objective_hash, "source": choice["source"],
                   "provenance": "synthetic", "target_source": "utm", "parameter": PARAMETER,
                   "value_mm": width, "request_sha256": choice["request_sha256"]}
        history.candidate(lineage)
        return candidate, lineage


def continue_study(owner, workspace, packet):
    require_boundary()
    selection = Followup.model_validate(packet)
    run = run_directory(owner._deps.run_root, owner._state.run_id)
    path = checkpoint(run)
    with cycle.access(path.parent):
        state = cycle.read(path)
        plan = state["plan"]
        if (plan.get("sea_proposal_sha256") != selection.proposal_sha256 or state["digest"] != selection.route_digest
                or state["approved"] != selection.route_digest or state["inflight"] is not None):
            raise ValueError("Approve this exact follow-up proposal and route before admission")
        service = objective_service(owner)
        design_service = workspace()
        store = design_service.store.data
        profile = reviewed_profile(owner, plan, store=store, check_history=False)
        if selection.recover_next and "sea_observation" not in profile:
            raise ValueError("No accepted observation exists to recover")
        if "sea_observation" in profile and not selection.recover_next:
            raise ValueError("This proposal already consumed an observation; inspect the saved profile receipt")
        history = restore_history(store, profile, service, memory_root=owner._paths.memory_root)
        extra, receipt = history.read_observation(service, run, state, profile)
        result = rank_candidates(history.study, history.condition, history.seeds, history.candidates,
                                 receipt["remaining_budget"], additional=[*history.accepted, extra])
        receipt["status"] = result["status"]
        next_choice = result["next"]
        if next_choice:
            choice = {k: next_choice[k] for k in ("source", PARAMETER, "request_sha256")}
            key = continuation_key(history.root_key, selection.proposal_sha256, receipt, choice)
            receipt["next"] = {**choice, "proposal_sha256": key}
            result["proposal_sha256"] = key
        else:
            receipt["next"] = None
        # A new Design draft is a separate operator action, even when another pair is affordable.
        with design_service.lock:
            if design_service.store.data is not store:
                raise ValueError("Design workspace changed during admission; review and retry")
            reviewed_profile(owner, plan, store=store, check_history=False)
            design_service.claim_sea_observation(profile["id"], profile["revision"], selection.proposal_sha256, receipt,
                                                 recover=selection.recover_next)
        return {**result, "additional_observation": extra, "charged_cost": 0 if selection.recover_next else receipt["charged_cost"],
                "recovered": selection.recover_next,
                "previous_budget": receipt["remaining_budget"] if selection.recover_next else history.budget, "accepted_steps": len(history.accepted) + 1,
                "root_proposal_sha256": history.root_key, "parent_proposal_sha256": selection.proposal_sha256}


def benchmark_followup(owner, workspace, packet):
    response = {"tool":"bo.sea_followup", "strategies":{}}
    try:
        choice = continue_study(owner, workspace, packet)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        message = f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
    except OSError:
        message = "Could not read or persist the reviewed follow-up evidence"
    except (ValueError, TypeError, KeyError, RuntimeError, ImportError) as exc:
        message = str(exc)
    else:
        return {**response, "ok": True, "strategies": {"multi_fidelity_bo": choice}}
    return {**response, "ok": False, "failure": {"failure_code": "SEA_STUDY_HOLD", "message": message}}
