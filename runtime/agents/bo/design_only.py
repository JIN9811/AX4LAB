"""Independent next Design request for one measured, uncharacterized specimen."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode
from utils.gyroid_contract import parameter_space, validate_candidate, validate_manufacturing_point

KEY = "next_design_preview"


class Exploration(BaseModel):
    """A separate, reviewed design space, never an assertion about a supplied part."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    cell_size_bounds_mm: list[float] = Field(min_length=2, max_length=2)
    wall_thickness_bounds_mm: list[float] = Field(min_length=2, max_length=2)

    seed: int | None = Field(default=None, ge=0, le=2**32 - 1)

    @model_validator(mode="after")
    def valid_domain(self):
        bounds = parameter_space(self.model_dump(exclude={"seed"}), required=True)
        for cell in bounds["cell_size_mm"]:
            for wall in bounds["wall_thickness_mm"]:
                validate_manufacturing_point(cell, wall, {})
        return self


def exploration_seed(review, identity):
    """Replay historical agreements, honor a fixed seed, or derive one per new run."""
    if "sampling" not in review:
        return 7
    sampling = review["sampling"]
    if sampling == {"policy": "per_run_v1"}:
        # A manually loaded part has no known design. Raw outcomes must not bias the proposal.
        source = {k: identity[k] for k in ("run_id", "experiment_id", "specimen_id")}
        return int(fingerprint(["ax4lab.exploration.v1", source])[:8], 16)
    if isinstance(sampling, dict) and sampling.get("policy") == "fixed":
        seed = sampling.get("seed")
        if type(seed) is int and 0 <= seed < 2**32 and set(sampling) == {"policy", "seed"}:
            return seed
    raise ValueError("Invalid next design sampling policy")


def design_only_request(agent, state, observation):
    boundary = state.run_metadata.get("orchestrator_planning_boundary") or {}
    request = boundary.get(KEY)
    if not request:
        return None
    review = request["review"]
    size = state.current_experiment_spec["specimen_size_mm"]
    proof = dict(
        run_id=state.run_id,
        experiment_id=state.experiment_id,
        specimen_id=state.current_experiment_spec["specimen_id"],
        loop=state.loop_count,
        observation_id=observation["observation_id"],
        csv_sha256=observation["sha256"],
    )
    if (
        state.mode != Mode.LIVE
        or state.loop_count != 0
        or not boundary.get("workcell_review_required")
        or request["digest"]
        != fingerprint(dict(review=review, boundary=boundary["key"], run_id=state.run_id))
        or review["size"] != size
        or review["output"] != "design_only"
        or review["geometry"] != "gyroid"
        or any(observation[k] != proof[k] for k in ("run_id", "experiment_id", "specimen_id"))
        or observation.get("parameters") != {}
    ):
        raise ValueError("Independent design request does not match the reviewed observation")
    bounds = Exploration.model_validate(review["bounds"]).model_dump(exclude={"seed"})
    domain = {
        **agent.DEFAULT_PARAMETER_SPACE,
        **parameter_space(bounds, required=True),
        "bottom_cap_enabled": [False],
        "top_cap_enabled": [False],
        "skin_thickness_mm": [0.0],
    }
    # The prior's geometry is unobserved. Only the sealed source identity and dimensions transfer.
    sample = agent.initial_design_request(state, seed=exploration_seed(review, proof), approved_space=domain)
    excluded = []
    from workspaces.design.campaign import _campaign_request
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import describe_request

    catalog = DesignCatalog()
    for entry in sample["points"]:
        if entry["status"] not in ("next", "planned"):
            continue
        point = entry["parameters"]
        validate_candidate(point, domain)
        validate_manufacturing_point(point["cell_size_mm"], point["wall_thickness_mm"], bounds)
        proposal = dict(
            schema="ax4lab.next_design.v1",
            source=proof,
            review_digest=request["digest"],
            used_as_training_point=False,
            specimen_size_mm=size,
            bounds=bounds,
            sampler=sample["sampler"],
            seed=sample["seed"],
            index=entry["index"],
            cell_size_mm=point["cell_size_mm"],
            wall_thickness_mm=point["wall_thickness_mm"],
        )
        candidate = _campaign_request(_payload(proposal), catalog)
        estimate = describe_request(candidate, catalog)["mesh_plan"]
        if estimate["inspection"] == "over_limit":
            excluded.append(dict(index=entry["index"], **estimate))
            continue
        return dict(proposal, mesh_plan=estimate, excluded=excluded, geometry_request=candidate)
    raise ValueError("No initial design fits the inspection budget")


def _payload(proposal):
    return dict(
        geometry_type="gyroid",
        gyroid_parameterization="wall_cell_v1",
        specimen_size_mm=proposal["specimen_size_mm"],
        cell_size_mm=proposal["cell_size_mm"],
        wall_thickness_mm=proposal["wall_thickness_mm"],
        tpms_resolution=128,
        bottom_cap_enabled=False,
        top_cap_enabled=False,
        skin_thickness_mm=0.0,
        boundary_cleanup=True,
        defect_ratio=0.0,
        anisotropy_ratio=1.0,
        orientation_deg=0.0,
    )
