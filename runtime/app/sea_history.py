"""Rebuild the bounded SEA training history from approved runs and Design receipts."""
from dataclasses import dataclass, field
from decimal import Decimal
import json
from pathlib import Path

from app.run_recovery import run_directory
from app.sea_design_review import proposal_identity
from experiments.disconnected_lab import cycle, sea
from experiments.disconnected_lab.contracts import digest
from experiments.disconnected_lab.provenance import artifact_path
from experiments.disconnected_lab.sea_study import MAX_CANDIDATES, PARAMETER, Study, admitted_candidates, observation_anchor
from learning.discrete_source_kg import observation_cost
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import request_sha256


def checkpoint(run):
    return artifact_path(run, "disconnected_lab/checkpoint.json")


def profile_for(store, proposal):
    profile = store["profiles"].get(store.get("sea_drafts", {}).get(proposal))
    if not profile or profile.get("sea_proposal", {}).get("proposal_sha256") != proposal:
        raise ValueError("Missing original SEA Design profile")
    return profile


def continuation_key(root_key, parent_key, receipt, choice):
    return digest({"schema": "ax4lab.sea_continuation.v1", "root": root_key, "parent": parent_key,
                   "admission": receipt, "choice": choice})


@dataclass
class History:
    study: Study
    condition: dict
    seeds: list
    candidates: list
    root_key: str
    budget: float
    accepted: list = field(default_factory=list)

    def candidate(self, origin):
        width = origin["value_mm"]
        candidate = self.candidates[self.study.candidate_spoke_thickness_mm.index(width)]
        if (origin["objective_hash"] != self.study.objective_hash or origin["target_source"] != "utm"
                or origin["parameter"] != PARAMETER or origin["provenance"] != "synthetic"
                or origin["source"] not in {"fem", "utm"} or request_sha256(candidate) != origin["request_sha256"]):
            raise ValueError("The proposal objective, source or candidate changed")
        return candidate

    def read_observation(self, service, run, state, profile):
        plan = state["plan"]
        design = plan["design"]
        origin = profile["sea_proposal"]
        source = origin["source"]
        if (plan["run_id"] != run.name or plan.get("sea_proposal_sha256") != origin["proposal_sha256"]
                or design["design_profile_id"] != profile["id"] or not design.get("publication_sha256")
                or design["design_profile_revision"] != profile["revision"] or profile["revision"] < 2
                or design["request_sha256"] != origin["request_sha256"]
                or request_sha256(profile["request"]) != origin["request_sha256"]):
            raise ValueError("The approved Design revision or publication changed")
        compiled = service.compiled_for_run(run.name)
        if compiled.objective_hash != self.study.objective_hash or sea.reviewed_context(run, plan, compiled) != plan["sea"]:
            raise ValueError("The source objective or approved loading protocol changed")
        rows = sea.completed_sources(run / "disconnected_lab", state, compiled, state["digest"], [source], run / "structured.jsonl")
        ref = {k: plan[k] for k in ("run_id", "specimen_id", "design")}
        ref["route_digest"] = state["digest"]
        spec = json.loads(sea.verified_bytes(run, Path("planning") / plan["specimen_id"] / "experiment_spec.json",
                                             plan["sea"]["specification_sha256"]))
        criteria, anchor = observation_anchor(ref, plan, spec, rows, DesignCatalog())
        # The physical-source fixture uses its own CAS mass and has no modeled mass method.
        keys = self.condition.keys() - {"catalog_setup"}
        if source == "utm":
            keys = keys - {"modeled_mass_method"}
        if anchor[PARAMETER] != origin["value_mm"] or any(criteria[k] != self.condition[k] for k in keys):
            raise ValueError("Additional source conditions or geometry differ")
        row = anchor["sources"][source]
        for prior in (*self.seeds, *self.accepted):
            previous = prior["sources"].get(source)
            if (prior["run_id"] == run.name or (previous and (prior[PARAMETER] == anchor[PARAMETER]
                    or previous["observation_id"] == row["observation_id"]))):
                raise ValueError("Duplicate SEA run or source observation")
        # Use decimal stage prices for the ledger; the acquisition works in floating point.
        price = Decimal(str(observation_cost(self.study.synthetic_costs.model_dump(), source, decimal_prices=True)))
        remaining = Decimal(str(self.budget)) - price
        if remaining < 0:
            raise ValueError("The remaining study budget cannot fund this source")
        receipt = {"run_id": run.name, "specimen_id": plan["specimen_id"], "route_digest": state["digest"],
                   "design_profile_revision": profile["revision"], "stl_sha256": design["stl_sha256"],
                   "source": source, "observation_id": row["observation_id"], "curve_sha256": row["curve_sha256"],
                   "observation_sha256": digest(anchor), "charged_cost": float(price), "remaining_budget": float(remaining)}
        return anchor, receipt

    def verify_saved_step(self, service, run, state, profile):
        anchor, expected = self.read_observation(service, run, state, profile)
        saved = profile["sea_observation"]
        if any(saved[k] != v for k, v in expected.items()) or saved.get("status") != "proposal" or not saved.get("next"):
            raise ValueError("The preceding observation, budget or continuation receipt changed")
        next_choice = saved["next"]
        choice = {k: next_choice[k] for k in ("source", PARAMETER, "request_sha256")}
        key = continuation_key(self.root_key, profile["sea_proposal"]["proposal_sha256"],
                               {**expected, "status": "proposal"}, choice)
        if next_choice.get("proposal_sha256") != key:
            raise ValueError("The Design receipt does not identify this next proposal")
        self.accepted.append(anchor)
        self.budget = expected["remaining_budget"]
        return key, choice


def restore_history(store, current, service, *, memory_root=None):
    """Replay parent links oldest first. One receipt can occupy only one finite source/geometry pair."""
    chain = [current]
    seen = {current["sea_proposal"]["proposal_sha256"]}
    while parent := chain[-1]["sea_proposal"].get("parent_proposal_sha256"):
        if parent in seen or len(chain) >= 2 * MAX_CANDIDATES:
            raise ValueError("Invalid or cyclic SEA proposal history")
        seen.add(parent)
        chain.append(profile_for(store, parent))
    root = chain[-1]["sea_proposal"]
    packet = {**root["study_options"], "objective_hash": root["objective_hash"], "references": root["references"]}
    scope = root["origin_scope"]
    from app.sea_setup_origin import replay_catalog_scope
    catalog_setup = replay_catalog_scope(service.store.run_root, memory_root, root)
    study, condition, seeds, candidates = admitted_candidates(packet, service, scope[0], catalog_setup=catalog_setup)
    root_key = root["proposal_sha256"]
    history = History(study, condition, seeds, candidates, root_key, study.remaining_budget)
    history.candidate(root)
    idx = study.candidate_spoke_thickness_mm.index(root["value_mm"])
    if root_key != proposal_identity(scope, packet, condition, seeds, idx, root["source"], root["request_sha256"]):
        raise ValueError("The original SEA proposal evidence changed")
    for parent, child in zip(reversed(chain), reversed(chain[:-1])):
        run = run_directory(service.store.run_root, parent["sea_observation"]["run_id"])
        path = checkpoint(run)
        with cycle.access(path.parent):
            key, choice = history.verify_saved_step(service, run, cycle.read(path), parent)
        selected = child["sea_proposal"]
        history.candidate(selected)
        if (selected["proposal_sha256"] != key or selected["root_proposal_sha256"] != root_key
                or selected["value_mm"] != choice[PARAMETER] or selected["source"] != choice["source"]
                or selected["request_sha256"] != choice["request_sha256"]):
            raise ValueError("The proposed Design differs from its preceding decision")
    return history
