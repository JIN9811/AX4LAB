"""Proposal-only J/g study over completed, recorded straight-spoke tire rehearsals."""
import json
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from experiments.disconnected_lab import cycle, sea
from experiments.disconnected_lab.contracts import Name
from experiments.multi_fidelity_strategy import Contract, Nonnegative, Positive, SourceCosts
from learning.discrete_source_kg import choose, observation_cost
from tools.repository_layout.sandbox import require_boundary
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, request_sha256

MAX_CANDIDATES = 16
PARAMETER = "spoke_thickness_mm"
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
RunID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,191}$")]


class Design(Contract):
    candidate_id: str
    design_profile_id: str
    design_profile_revision: int = Field(strict=True, gt=0)
    request_sha256: Sha256
    stl_sha256: Sha256


class Reference(Contract):
    run_id: RunID
    specimen_id: Name
    route_digest: Sha256
    design: Design


class SourceNoise(Contract):
    fem: Positive
    utm: Positive


class Study(Contract):
    schema_id: Literal["ax4lab.sea_study.v1"] = Field(alias="schema")
    objective_hash: Sha256
    setup_proposal_id: str | None = Field(default=None, min_length=1, max_length=128)
    references: list[Reference] = Field(min_length=2, max_length=8)
    candidate_spoke_thickness_mm: list[Positive] = Field(min_length=3, max_length=MAX_CANDIDATES)
    synthetic_costs: SourceCosts
    remaining_budget: Nonnegative
    noise_sd_j_per_g: SourceNoise
    prior_scale_j_per_g: Positive

    @model_validator(mode="after")
    def distinct(self):
        if len({r.run_id for r in self.references}) != len(self.references):
            raise ValueError("Each completed rehearsal can supply only one paired anchor")
        if len(set(self.candidate_spoke_thickness_mm)) != len(self.candidate_spoke_thickness_mm):
            raise ValueError("Candidate spoke thicknesses must be unique")
        costs = self.synthetic_costs.model_dump()
        if self.remaining_budget < min(observation_cost(costs, source, decimal_prices=True) for source in ("fem", "utm")):
            raise ValueError("Remaining budget cannot fund a FEM observation or fabrication plus UTM")
        return self


def read_anchor(service, ref, objective_hash, catalog):
    run = service.store.run_root / ref.run_id
    root = run / "disconnected_lab"
    checkpoint = root / "checkpoint.json"
    if checkpoint.resolve() != checkpoint or not checkpoint.is_file():
        raise ValueError("Missing direct rehearsal checkpoint")
    with cycle.access(root):
        state = cycle.read(checkpoint)
        plan = state["plan"]
        design = plan.get("design") or {}
        if (plan["run_id"] != ref.run_id or plan["specimen_id"] != ref.specimen_id
                or any(design.get(key) != value for key, value in ref.design.model_dump().items())
                or plan["plan_source"] != "submitted_fixture"):
            raise ValueError("Expected the exact specimen, revision and STL from a submitted fixture")
        compiled = service.compiled_for_run(ref.run_id)
        if compiled.objective_hash != objective_hash or sea.reviewed_context(run, plan, compiled) != plan.get("sea"):
            raise ValueError("Objective binding, interval or archived specification changed")
        rows = sea.completed_sources(root, state, compiled, ref.route_digest, ("utm", "fem"), run / "structured.jsonl")
        protocol = plan["sea"]
        path = Path("planning") / ref.specimen_id / "experiment_spec.json"
        spec = json.loads(sea.verified_bytes(run, path, protocol["specification_sha256"]))

    return observation_anchor(ref.model_dump(), plan, spec, rows, catalog)


def observation_anchor(reference, plan, spec, rows, catalog):
    protocol = plan["sea"]
    request = spec["geometry_request"]
    if request["module_id"] != "airless_tire_designer" or request["geometry_id"] != "airless_straight":
        raise ValueError("This study varies straight-spoke thickness within one tire family")
    provider = catalog.resolve(request["module_id"], request["geometry_id"], request["provider_version"])
    material = spec.get("material")
    if (not isinstance(material, str) or not material.strip()
            or spec["geometry_receipt"].get("source_fingerprint") != provider["source_fingerprint"]):
        raise ValueError("Matching archived material and current geometry provider are required")
    parameters = request["parameters"].copy()
    width = parameters.pop(PARAMETER)
    condition = {
        "family": {**request, "parameters": parameters}, "material": material, "goal": plan["goal"],
        "protocol": {key: value for key, value in protocol.items() if key not in {"stl_sha256", "specification_sha256"}},
        "provider_sha256": provider["source_fingerprint"], "modeled_mass_method": rows["fem"]["mass"]["method"] if "fem" in rows else None,
        "fabrication": {k: spec.get(k) for k in ("printer_profile", "layer_height_mm", "nozzle_diameter_mm")},
    }
    sources = {}
    for source, row in rows.items():
        evaluation = row["evaluation"]
        if evaluation["fidelity"] != "synthetic" or not evaluation["feasible"] or row["unit"] != "J/g":
            raise ValueError("Only eligible synthetic J/g observations can enter this offline study")
        sources[source] = {"value_j_per_g": evaluation["raw_value"], "fidelity": evaluation["fidelity"],
                           "source": row["source"], "mass": row["mass"], "curve_sha256": row["curve"]["sha256"],
                           "curve_path": row["curve"]["path"], "observation_id": evaluation["observation_id"]}
    return condition, {**reference, PARAMETER: width, "sources": sources}


def approved_catalog_scope(study, current_run, condition, catalog_setup):
    from orchestrator.approval_binding import fingerprint
    from workspaces.design.setup_domain import family_hash, is_catalog_domain

    proposal = study.setup_proposal_id
    if catalog_setup is None:
        if proposal is not None:
            raise ValueError("The reviewed catalog Setup is unavailable")
        return None
    records = catalog_setup(current_run, proposal)
    if records is None and proposal is None:
        return None
    if not proposal or not isinstance(records, dict):
        raise ValueError("An exact approved catalog Setup is required")
    domain, binding = records["domain"], records["binding"]
    if (not is_catalog_domain(domain) or binding["run_id"] != current_run or not binding["session_id"]
            or set(binding["revisions"]) != {proposal} or binding["space_sha256"] != fingerprint(domain)):
        raise ValueError("The catalog Setup approval or owner receipt changed")
    if (domain["parameter"], domain["unit"]) != (PARAMETER, "mm"):
        raise ValueError("The catalog Setup coordinate differs from this SEA study")
    if (domain["provider_sha256"] != condition["provider_sha256"]
            or domain["family_sha256"] != family_hash(condition["family"], PARAMETER)):
        raise ValueError("The catalog Setup provider or fixed geometry family changed")
    lower, upper = domain["bounds"]
    if not all(lower <= value <= upper for value in study.candidate_spoke_thickness_mm):
        raise ValueError("SEA candidate coordinates fall outside the approved catalog bounds")
    return binding


def admitted_candidates(packet, service, current_run, *, catalog_setup=None):
    require_boundary()
    if os.environ.get("AX4LAB_DISCONNECTED_LAB") != "1":
        raise ValueError("The disconnected laboratory must be enabled")
    study = Study.model_validate(packet)
    if service is None or current_run not in {ref.run_id for ref in study.references}:
        raise ValueError("A referenced run must be the current test run with an active objective service")
    catalog = DesignCatalog()
    widths = study.candidate_spoke_thickness_mm
    condition, anchors = None, []
    for ref in study.references:
        criteria, anchor = read_anchor(service, ref, study.objective_hash, catalog)
        if condition is not None and condition != criteria:
            raise ValueError("Material, geometry family, fabrication or loading conditions differ")
        condition = criteria
        width = anchor[PARAMETER]
        if width not in widths or any(a[PARAMETER] == width or a["design"]["stl_sha256"] == ref.design.stl_sha256 for a in anchors):
            raise ValueError("Paired anchors must identify distinct eligible geometries and STLs")
        anchors.append(anchor)

    family = condition["family"]
    binding = approved_catalog_scope(study, current_run, condition, catalog_setup)
    if binding is not None:
        condition["catalog_setup"] = binding
    candidates = [normalize_request({**family, "parameters": {**family["parameters"], PARAMETER: width}}, catalog)
                  for width in widths]
    if any(request_sha256(candidates[widths.index(a[PARAMETER])]) != a["design"]["request_sha256"] for a in anchors):
        raise ValueError("Candidate coordinates do not reproduce the archived design requests")
    return study, condition, anchors, candidates


def propose_sea(packet, service, current_run, *, catalog_setup=None):
    study, condition, anchors, candidates = admitted_candidates(packet, service, current_run, catalog_setup=catalog_setup)
    return rank_candidates(study, condition, anchors, candidates, study.remaining_budget)


def rank_candidates(study, condition, anchors, candidates, budget, *, additional=()):
    widths = study.candidate_spoke_thickness_mm
    observations = [*anchors, *additional]
    training = [(widths.index(anchor[PARAMETER]), source, row["value_j_per_g"])
                for anchor in observations for source, row in anchor["sources"].items()]
    costs = study.synthetic_costs.model_dump()
    noise = study.noise_sd_j_per_g.model_dump()
    trace = choose(widths, training, costs, budget, noise_sd=noise, scale=study.prior_scale_j_per_g,
                   unit="j_per_g")
    if trace["next"] is None and not additional:
        raise ValueError("No affordable, unobserved source and geometry pair: " + str(trace["stop"]))
    for row in trace["scores"]:
        row[PARAMETER] = widths[row["index"]]
    choice = trace["next"]
    if choice is not None:
        candidate = candidates[choice["index"]]
        choice = {**choice, "geometry_request": candidate, "request_sha256": request_sha256(candidate)}
    return {**trace, "next": choice, "status": "proposal" if choice else "stopped", "provenance": "synthetic", "objective_hash": study.objective_hash, "unit": "J/g",
            "backend_active": "botorch", "acquisition": "finite_target_knowledge_gradient_per_cost",
            "candidate_spoke_thickness_mm": widths, "best_predicted_spoke_thickness_mm": widths[trace["recommendation"]],
            "synthetic_costs": costs, "remaining_budget": budget,
            "cost_unit": "synthetic_budget_unit", "noise_sd_j_per_g": noise, "prior_scale_j_per_g": study.prior_scale_j_per_g,
            "condition": condition, "anchors": anchors}
