"""Scientific prerequisites and admissible operations for the disconnected workcell."""
import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

LIVE_ARCHIVE_SOURCE = "live_archived_design_fixture"

PREREQUISITES = {
    "x2d.prepare": None, "b601.transfer": "x2d.prepare",
    "cas.mass": "b601.transfer", "qm100te.compression": "cas.mass",
}
Name = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,59}$")]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Step(Contract):
    id: Name
    action: Literal["x2d.prepare", "b601.transfer", "cas.mass", "qm100te.compression"]
    after: list[Name] = Field(max_length=1)


class Route(Contract):
    steps: list[Step] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def validate_route(self):
        names = {s.action:s.id for s in self.steps}
        if set(names) != PREREQUISITES.keys() or len(set(names.values())) != len(self.steps):
            raise ValueError("Exactly one distinct node per registered capability is required")
        for node in self.steps:
            dependency = PREREQUISITES[node.action]
            if node.after != ([names[dependency]] if dependency else []):
                raise ValueError("Dependency does not supply the required specimen evidence")
        return self


class FEMResultStep(Contract):
    id: Name
    action: Literal["fem.review_result"]
    after: list[Name] = Field(max_length=0)


class FEMResultRoute(Contract):
    steps: list[FEMResultStep] = Field(min_length=1, max_length=1)


def is_fem_result_route(route):
    return [step["action"] for step in route["steps"]] == ["fem.review_result"]


class ResearchOrigin(Contract):
    run_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
    decision_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    balance_profile_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None


class Review(Contract):
    research_origin: ResearchOrigin | None = None
    goal: str = Field(min_length=1, max_length=512)
    specimen_id: Name
    route: Route | FEMResultRoute
    sea_proposal_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    use_planning_design: bool = Field(default=False, strict=True)
    live_preview: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    sea_objective_hash: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    fem_result: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def result_review(self):
        fem_only = isinstance(self.route, FEMResultRoute)
        if self.research_origin:
            if (not self.use_planning_design or not self.sea_objective_hash or self.live_preview is not None
                    or self.sea_proposal_sha256 or fem_only != bool(self.fem_result)
                    or fem_only == bool(self.research_origin.balance_profile_id)):
                raise ValueError("A research branch requires its own final Design and exact source inputs")
        elif self.sea_proposal_sha256:
            if (not self.use_planning_design or not self.sea_objective_hash or self.live_preview is not None
                    or fem_only != bool(self.fem_result)):
                raise ValueError("Review only the selected source for the archived SEA Design")
        elif fem_only:
            raise ValueError("FEM result review requires its SEA proposal")
        return self


class Reference(Contract):
    branch_scope_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class MassFixture(Contract):
    run_id: str
    specimen_id: Name
    cycle: int = Field(strict=True)
    unit: Literal["g", "mg", "kg"]
    tare: list[float] = Field(max_length=12)
    gross: list[float] = Field(max_length=12)


class Advance(Reference):
    mass: MassFixture | None = None


class Resume(Advance):
    mass_attempt: int | None = Field(default=None, gt=0, strict=True)
