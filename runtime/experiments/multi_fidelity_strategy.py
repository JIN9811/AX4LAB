"""Proposal-only source selection on a finite grid of registered designs."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from experiments.disconnected_lab import verification_kit_enabled
from learning.discrete_source_kg import MAX_WIDTHS, choose

STRATEGY = "multi_fidelity_bo"
SEA_SCHEMA = "ax4lab.sea_study.v1"
CATALOG_SCHEMA = "ax4lab.catalog_study.v1"
Positive = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Identifier = Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceCosts(Contract):
    fem: Positive
    utm: Positive
    fabrication: Positive


class Observation(Contract):
    width_mm: Positive
    source: Literal["utm", "fem"]
    strength_mpa: Nonnegative
    condition_id: Identifier
    provenance: Literal["synthetic_utm", "synthetic_fem"]


class Study(Contract):
    """One material, geometry family and load case per approved condition."""
    condition_id: Identifier
    widths_mm: list[Positive] = Field(min_length=2, max_length=MAX_WIDTHS)
    costs: SourceCosts
    remaining_budget: Nonnegative
    observations: list[Observation] = Field(min_length=1, max_length=2 * MAX_WIDTHS)

    @model_validator(mode="after")
    def validate_evidence(self):
        if len(set(self.widths_mm)) != len(self.widths_mm):
            raise ValueError("Candidate widths must be unique")
        for row in self.observations:
            if row.condition_id != self.condition_id or row.width_mm not in self.widths_mm:
                raise ValueError("Observation is outside the approved study")
            if row.provenance != f"synthetic_{row.source}":
                raise ValueError("Source and provenance differ")
        return self


Coordinate = Annotated[int, Field(strict=True)] | Annotated[float, Field(strict=True, allow_inf_nan=False)]


class SourceNoise(Contract):
    fem: Positive
    utm: Positive


class CatalogObservation(Contract):
    coordinate: Coordinate
    value: Nonnegative
    source: Literal["utm", "fem"]
    condition_id: Identifier
    provenance: Literal["synthetic_utm", "synthetic_fem"]


class CatalogStudy(Contract):
    """A synthetic study varies one active field within one installed representation."""

    schema_id: Literal[CATALOG_SCHEMA] = Field(alias="schema")
    condition_id: Identifier
    geometry_request: dict
    parameter: Identifier
    candidate_values: list[Coordinate] = Field(min_length=2, max_length=MAX_WIDTHS)
    metric_id: Identifier
    direction: Literal["maximize", "minimize"]
    costs: SourceCosts
    remaining_budget: Nonnegative
    noise_sd: SourceNoise
    prior_scale: Positive
    observations: list[CatalogObservation] = Field(min_length=1, max_length=2 * MAX_WIDTHS)


def _catalog_proposal(packet):
    from workspaces.design.domains import DomainRegistry
    from workspaces.design.engine import normalize_request, request_sha256

    study = CatalogStudy.model_validate(packet)
    registry = DomainRegistry()
    base = normalize_request(study.geometry_request, registry.catalog)
    domain = registry.for_spec(base)
    axis = next((f for f in domain.get("variables", []) if f["key"] == study.parameter), None)
    if not axis or axis["type"] not in ("number", "integer"):
        raise ValueError("Select an active numeric design field from the domain package")
    metric = next((m for m in domain["objectives"] if m["metric_id"] == study.metric_id), None)
    if not metric:
        raise ValueError("Select a registered objective from the domain package")

    grid = study.candidate_values
    indices = {value: index for index, value in enumerate(grid)}
    if len(indices) != len(grid):
        raise ValueError("Candidate coordinates must be unique")
    sign = 1 if study.direction == "maximize" else -1
    observations = []
    for row in study.observations:
        if (row.condition_id != study.condition_id or row.coordinate not in indices
                or (axis["type"] == "integer" and type(row.coordinate) is not int)):
            raise ValueError("Observation is outside the catalog study")
        if row.provenance != f"synthetic_{row.source}":
            raise ValueError("Source and provenance differ")
        observations.append((indices[row.coordinate], row.source, sign * row.value))

    # Keep the existing geometry preflight and any explicit specimen envelope.
    # An omitted envelope may be derived by the provider as the coordinate changes.
    candidates = []
    for value in grid:
        parameters = {**base["parameters"], study.parameter: value}
        candidate = normalize_request({**study.geometry_request, "parameters": parameters}, registry.catalog)
        if candidate["parameters"] != parameters:
            raise ValueError("The provider changed a proposed design coordinate")
        candidates.append(candidate)

    costs, noise = study.costs.model_dump(), study.noise_sd.model_dump()
    decision = choose(grid, observations, costs, study.remaining_budget,
                      noise_sd=noise, scale=study.prior_scale, unit="metric")
    # KG maximizes utility. The reported posterior and bias retain the original metric sign.
    decision["target_means"] = [sign * v for v in decision["target_means"]]
    decision["fem_offset"] *= sign
    for score in decision["scores"]:
        score["coordinate"] = grid[score["index"]]
    choice = decision["next"]
    if choice:
        selected = candidates[choice["index"]]
        decision["next"] = {**choice, "geometry_request": selected,
                            "request_sha256": request_sha256(selected)}
    json.dumps(decision, allow_nan=False)
    return {
        **decision, "schema": CATALOG_SCHEMA, "status": "proposal" if choice else "stopped",
        "provenance": "synthetic",
        "domain_package": registry.reference(base["module_id"]), "geometry_id": base["geometry_id"],
        "representation": base["representation"], "condition_id": study.condition_id,
        "parameter": study.parameter, "parameter_label": axis["label"], "parameter_unit": axis["unit"],
        "candidate_values": grid, "metric_label": metric["label"],
        "recommended_value": grid[decision["recommendation"]],
        "objective": f"{study.direction} {study.metric_id}", "direction": study.direction,
        "metric_id": study.metric_id, "unit": metric["unit"], "costs": costs,
        "remaining_budget": study.remaining_budget, "cost_unit": "synthetic_budget_unit",
        "prior_scale": study.prior_scale, "noise_sd": noise, "backend_active": "botorch",
        "acquisition": "finite_target_knowledge_gradient_per_cost",
    }


def propose(packet):
    if isinstance(packet, dict) and packet.get("schema") == CATALOG_SCHEMA:
        return _catalog_proposal(packet)
    study = Study.model_validate(packet)
    indices = {width: i for i, width in enumerate(study.widths_mm)}
    observations = [(indices[row.width_mm], row.source, row.strength_mpa) for row in study.observations]
    decision = choose(study.widths_mm, observations, study.costs.model_dump(), study.remaining_budget)
    for score in decision["scores"]:
        score["width_mm"] = study.widths_mm[score["index"]]
    return {**decision, "recommended_width_mm": study.widths_mm[decision["recommendation"]],
            "candidate_widths_mm": study.widths_mm, "backend_active": "botorch",
            "acquisition": "finite_target_knowledge_gradient_per_cost", "condition_id": study.condition_id,
            "objective": "maximize compressive_strength_mpa", "provenance": "synthetic"}


FOLLOWUP_SCHEMA = "ax4lab.sea_followup.v1"


def is_sea_followup(packet):
    return isinstance(packet, dict) and packet.get("schema") == FOLLOWUP_SCHEMA


def is_sea_study(packet):
    return isinstance(packet, dict) and packet.get("schema") == SEA_SCHEMA


def benchmark_study(payload, *, objective_service=None, catalog_setup=None):
    output = {"ok": False, "tool": "experiment.benchmark", "strategies": {}}
    packet = payload.get("multi_fidelity_study")
    sea_selected = is_sea_study(packet)
    catalog_selected = isinstance(packet, dict) and packet.get("schema") == CATALOG_SCHEMA
    try:
        if payload["strategies"] != [STRATEGY]:
            raise ValueError("Run the multi-fidelity strategy separately")
        if payload.get("bo_backend", "botorch") != "botorch":
            raise ValueError("The discrete-source strategy requires BoTorch")
        if sea_selected:
            if not verification_kit_enabled():
                raise ValueError("Recorded SEA studies require the disconnected verification environment.")
            from experiments.disconnected_lab.sea_study import propose_sea
            trace = propose_sea(packet, objective_service, payload.get("current_test_run"), catalog_setup=catalog_setup)
        else:
            trace = propose(packet)
    except (ImportError, ValueError, KeyError, OSError, RuntimeError, TypeError, OverflowError) as exc:
        if not catalog_selected and not sea_selected and not isinstance(exc, (ImportError, ValueError)):
            raise
        if isinstance(exc, ValidationError):
            error = exc.errors(include_input=False)[0]
            field = ".".join(map(str, error["loc"])) if sea_selected or catalog_selected else ""
            message = f"{field}: {error['msg']}" if field else str(error["msg"])
        else:
            message = str(exc)
        code = "SEA_STUDY_HOLD" if sea_selected else "MF_STUDY_UNAVAILABLE"
        return {**output, "failure": {"failure_code": code, "message": message}}
    return {**output, "ok": True, "strategies": {STRATEGY: trace}}
