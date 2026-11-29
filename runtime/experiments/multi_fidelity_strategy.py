"""Validated, proposal-only benchmark for finite airless-tire source selection."""

from experiments.disconnected_lab import verification_kit_enabled
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from learning.discrete_source_kg import MAX_WIDTHS, choose

STRATEGY = "multi_fidelity_bo"
SEA_SCHEMA = "ax4lab.sea_study.v1"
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


def propose(packet):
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
    try:
        if payload["strategies"] != [STRATEGY]:
            raise ValueError("Run the multi-fidelity strategy separately")
        if payload.get("bo_backend", "botorch") != "botorch":
            raise ValueError("The discrete-source strategy requires BoTorch")
        if sea_selected:
            import os
            if not verification_kit_enabled():
                raise ValueError("Recorded SEA studies require the disconnected verification environment.")
            from experiments.disconnected_lab.sea_study import propose_sea
            trace = propose_sea(packet, objective_service, payload.get("current_test_run"), catalog_setup=catalog_setup)
        else:
            trace = propose(packet)
    except (ImportError, ValueError, KeyError, OSError, RuntimeError, TypeError) as exc:
        if not sea_selected and not isinstance(exc, (ImportError, ValueError)):
            raise
        if isinstance(exc, ValidationError):
            error = exc.errors(include_input=False)[0]
            field = ".".join(map(str, error["loc"])) if sea_selected else ""
            message = f"{field}: {error['msg']}" if field else str(error["msg"])
        else:
            message = str(exc)
        code = "SEA_STUDY_HOLD" if sea_selected else "MF_STUDY_UNAVAILABLE"
        return {**output, "failure": {"failure_code": code, "message": message}}
    return {**output, "ok": True, "strategies": {STRATEGY: trace}}
