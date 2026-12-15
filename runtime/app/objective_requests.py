"""HTTP request models for objective operations."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from agents.bo.agent import BOAgent
from experiments.llambo import Study as LLAMBOStudy


class BOAgentRequest(BaseModel):
    """Request body for BO Workspace benchmark and agent execution."""

    strategy: str = "bo"
    strategy_control: Literal["configured", "adaptive"] = "configured"
    acquisition: str = "expected_improvement"
    budget: int = 8
    random_seed: int = 7
    kappa: float = 2.0
    xi: float = 0.01
    exploration_weight: float = 0.35
    exploitation_weight: float = 0.65
    llm_preference_enabled: bool = True
    llm_candidate_weight: float | str = "auto"
    top_k: int = 5
    bo_backend: str = "botorch"
    initial_sampler: str = "latin_hypercube"
    initial_design_size: int | Literal["auto"] = "auto"
    num_restarts: int = 12
    raw_samples: int = 256
    optimizer_timeout_s: float = 30.0
    parameter_space: dict[str, object] = Field(default_factory=dict)
    objective: dict[str, object] = Field(default_factory=dict)
    multi_fidelity_study: dict[str, object] | None = None
    llambo_study: LLAMBOStudy | None = None
    mode: Literal["test", "live", "virtual", "replay"] = "test"

    @model_validator(mode="after")
    def validate_continuous_domain(self) -> "BOAgentRequest":
        # Reject malformed bounds at the API boundary before save or execution.
        if self.strategy.strip().lower() == "llambo" or self.llambo_study is not None:
            if (self.strategy.strip().lower() != "llambo" or self.llambo_study is None or self.mode != "test"
                    or self.model_fields_set - {"strategy", "mode", "llambo_study"}):
                raise ValueError("LLAMBO requires explicit test mode scope and a standalone single-source study")
            return self
        if self.multi_fidelity_study:
            from experiments.multi_fidelity_strategy import STRATEGY, is_sea_followup, is_sea_study
            if (is_sea_study(self.multi_fidelity_study) or is_sea_followup(self.multi_fidelity_study)) and (self.strategy.strip().lower() != STRATEGY or self.mode != "test"):
                raise ValueError("SEA proposals require explicit multi_fidelity_bo and test mode")
        if self.strategy.strip().lower() == "multi_fidelity_bo":
            if self.mode == "live" or self.bo_backend != "botorch":
                raise ValueError("Select offline mode and BoTorch for this synthetic strategy")
            if self.objective or self.parameter_space:
                raise ValueError("The multi-fidelity study specifies the eligible geometries and objective")
        if self.parameter_space:
            BOAgent._two_variable_parameter_space(self.parameter_space)
        return self


class ObjectiveComposeRequest(BaseModel):
    intent: str = Field(..., min_length=1, max_length=4000)


class ObjectiveManualDraftRequest(BaseModel):
    spec: dict[str, object]
    operator: str = Field(..., min_length=1, max_length=160)
    revision_of: str | None = Field(default=None, min_length=1)


class ObjectiveReferenceRequest(BaseModel):
    objective_id: str = Field(..., min_length=1)
    version: int | None = Field(default=None, ge=1)


class ObjectivePreviewRequest(ObjectiveReferenceRequest):
    observations: list[dict[str, object]] = Field(default_factory=list)


class ObjectiveRevisionRequest(BaseModel):
    objective_id: str = Field(..., min_length=1)
    instruction: str = Field(..., min_length=1, max_length=4000)


class ObjectiveApprovalRequest(ObjectiveReferenceRequest):
    operator: str = Field(..., min_length=1)


class ObjectiveActivationRequest(BaseModel):
    objective_id: str = Field(..., min_length=1)
    version: int = Field(..., ge=1)
    run_id: str = Field(..., min_length=1)
    operator: str = Field(..., min_length=1)


class ObjectiveEvaluationRequest(BaseModel):
    run_id: str = Field(..., min_length=1)
    observation_id: str = Field(..., min_length=1)
    metrics: dict[str, object] = Field(default_factory=dict)
    uncertainty: float | dict[str, float] | None = None
    provenance_refs: list[str] = Field(default_factory=list)
    fidelity: str = "measured"


class ObjectiveCompareRequest(BaseModel):
    candidates: list[dict[str, object]] = Field(default_factory=list)
    observations: list[dict[str, object]] = Field(default_factory=list)
