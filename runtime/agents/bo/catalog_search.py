"""One reviewed numerical coordinate on a saved, version-pinned Design family."""

from copy import deepcopy
from math import isfinite

from learning.bo_parameter_space import BOParameterSpace, ParameterDimension
from orchestrator.approval_binding import fingerprint
from orchestrator.cycle_progress import planned_cycles
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, request_sha256
from workspaces.design.profile_reference import FIELDS, profile_reference
from workspaces.design.setup_domain import family_hash, is_catalog_domain

SCOPE = "approved_catalog_search"


def adaptive(contract):
    return (contract.get("optimization") or {}).get("scope") == SCOPE


def _controls(state, constraints, domain, budget, kind):
    from agents.bo.agent import BOAgent

    settings = BOAgent._run_settings(state)
    if settings.pop("parameter_space", None) != domain:
        raise ValueError("The registered BO settings no longer match the approved catalog")
    values, warnings = BOAgent.normalize_settings(settings)
    if warnings or values["strategy"] != "bo" or values["bo_backend"] != "botorch":
        raise ValueError("Select the BoTorch BO strategy for an adaptive catalog experiment")
    optimization = constraints.get("design_optimization") or {}
    initial = optimization.get("initial_design") or {}
    size = constraints.get(
        "initial_design_size", initial.get("size", values["initial_design_size"])
    )
    if size == "auto":
        size = _space(domain, kind).initial_design_size
    seed = values["random_seed"]
    if (
        type(size) is not int
        or size < 2
        or not 0 <= seed < 2**32
        or initial.get("sampler", "latin_hypercube") != "latin_hypercube"
        or size != initial.get("size", size)
    ):
        raise ValueError("Review the initial LHS count and seed")
    if kind == "integer" and budget > domain["bounds"][1] - domain["bounds"][0] + 1:
        raise ValueError("The experiment count exceeds the distinct integer designs available")
    return dict(
        scope=SCOPE,
        status="active",
        seed=seed,
        initial_design_size=min(size, budget),
        parameter=domain["parameter"],
        bounds=deepcopy(domain["bounds"]),
        unit=domain["unit"],
        kind=kind,
        **{
            k: values[k]
            for k in ("acquisition", "kappa", "raw_samples", "num_restarts", "optimizer_timeout_s")
        },
    )


def _space(domain, kind):
    key = domain["parameter"]
    low, high = domain["bounds"]
    if kind == "integer":
        return BOParameterSpace(
            dimensions=(ParameterDimension(key, "discrete", tuple(range(low, high + 1))),)
        )
    return BOParameterSpace.from_mapping({key: [low, high]})


def _initial_values(domain, kind, count, seed):
    """One seeded sample per stratum. Integer levels are ordered, not categorical."""
    if kind == "integer":
        from random import Random

        low, high = domain["bounds"]
        levels = high - low + 1
        if not 1 <= count <= levels:
            raise ValueError("The initial design exceeds the distinct approved levels")
        rng = Random(seed)
        points = [
            low + rng.randrange(i * levels // count, (i + 1) * levels // count)
            for i in range(count)
        ]
        rng.shuffle(points)
        return points
    return [row[domain["parameter"]] for row in _space(domain, kind).lhs_points(count, seed=seed)]


def candidate(base, domain, kind, point):
    """Project only the approved coordinate and ask the primary provider to verify it."""
    key = domain["parameter"]
    low, high = domain["bounds"]
    if (
        type(point) not in (int, float)
        or not isfinite(point)
        or not low <= point <= high
        or kind == "integer"
        and type(point) is not int
    ):
        raise ValueError("The candidate is outside the approved catalog bounds")
    request = normalize_request(
        {**base, "parameters": {**base["parameters"], key: point}}, DesignCatalog()
    )
    if (
        request["parameters"][key] != point
        or family_hash(request, key) != domain["family_sha256"]
        or request["quality"] != "final"
    ):
        raise ValueError("A fixed catalog input changed")
    return request


def _accepted(state, plan, domain, total):
    meta = state.run_metadata
    pipeline = meta.get("specimen_pipeline")
    if pipeline:
        items = pipeline["items"]
        if not all(item["status"] == "accepted" for item in items) or pipeline["completed"] != len(
            items
        ):
            raise ValueError("Wait for all reserved catalog measurements before acquisition")
        ordered = sorted(items, key=lambda item: item["accepted_order"])
        rows = [item["catalog_observation"] for item in ordered]
        if pipeline["limit"] != total or any(
            item["accepted_order"] != order
            or item["ordinal"] != row["ordinal"]
            or item["specimen_id"] != row["specimen_id"]
            for order, (item, row) in enumerate(zip(ordered, rows), 1)
        ):
            raise ValueError("Accepted measurements and queue disagree")
    else:
        rows = meta.get("catalog_observations") or []
    if not all(
        isinstance(row, dict)
        and row.get("digest") == fingerprint({k: v for k, v in row.items() if k != "digest"})
        for row in rows
    ):
        raise ValueError("The accepted catalog measurements changed")
    if any(
        row.get("run_id") != state.run_id or row.get("experiment_id") != state.experiment_id
        for row in rows
    ) or {r["ordinal"] for r in rows} != set(range(1, len(rows) + 1)):
        raise ValueError("Accepted measurements belong to another run or schedule")
    validate_rows(dict(optimization=plan, catalog_domain=domain, total_cycles=total), rows)
    return rows


def publish(state, constraints, root, domain, binding, index, total):
    """Publish a Design input, never a changed copy of the selected saved profile."""
    from orchestrator.settings_setup import run_target
    from workspaces.design.setup_domain import _profile_coordinates
    from workspaces.design.agent_inputs import resolve_agent_inputs

    meta = state.run_metadata
    boundary = meta.get("orchestrator_planning_boundary") or {}
    if (
        not is_catalog_domain(domain)
        or not binding
        or binding != boundary.get("bo_setup_binding")
        or binding["space_sha256"] != fingerprint(domain)
        or binding["run_id"] != state.run_id
        or not 1 <= index <= total
        or total != planned_cycles(state)
        or index != state.loop_count + 1
    ):
        raise ValueError("Catalog Setup does not match this admitted run and cycle")
    if run_target(state, "design.profile") or any(
        k in constraints
        for k in (
            "geometry_candidates",
            "specimen_series",
            "parameter_space",
            "geometry_parameters",
            "cell_size_bounds_mm",
            "wall_thickness_bounds_mm",
            domain["parameter"],
        )
    ):
        raise ValueError("Conflicting locked shape or search coordinates")
    selected = resolve_agent_inputs(constraints, memory_root=root, require_saved_final=True)
    ref = profile_reference(domain)
    if not selected or profile_reference(selected) != ref:
        raise ValueError("Use the profile and revision confirmed in BO Setup")
    _, base, record, coordinates = _profile_coordinates(ref, root)
    if (
        base != selected["geometry_request"]
        or request_sha256(base) != domain["request_sha256"]
        or record["source_fingerprint"] != domain["provider_sha256"]
    ):
        raise ValueError("The saved catalog family or provider changed")
    kind = coordinates[domain["parameter"]]["type"]
    plan = _controls(state, constraints, domain, total, kind)
    subject = fingerprint([state.run_id, state.experiment_id, binding, total, plan])
    if meta.get("catalog_search_id", subject) != subject:
        raise ValueError("The catalog search changed while the run was active")
    plan["search_id"] = subject
    count = plan["initial_design_size"]
    if index <= count:
        points = _initial_values(domain, kind, count, plan["seed"])
        request = candidate(base, domain, kind, points[index - 1])
        plan.update(phase="initial_design", index=index, initial_values=points)
    else:
        proposal = meta.get("next_design_request") or {}
        rows = _accepted(state, plan, domain, total)
        prior = [row["digest"] for row in rows]
        if (
            len(prior) != index - 1
            # The Live card may shorten its long list of accepted observations.
            # Use its immutable receipt and check the full list against the journal below.
            or proposal.get("digest")
            != ((meta.get("bo_agent") or {}).get("next_design_request") or {}).get("digest")
            or any(proposal.get("value") == row["value"] for row in rows)
            or proposal.get("schema") != "catalog_acquisition.v1"
            or proposal.get("search_id") != subject
            or proposal.get("index") != index
            or proposal.get("accepted") != prior
            or proposal.get("digest")
            != fingerprint({k: v for k, v in proposal.items() if k != "digest"})
        ):
            raise ValueError("A current acquisition from all accepted measurements is required")
        request = candidate(base, domain, kind, proposal["value"])
        if proposal.get("request_sha256") != request_sha256(request):
            raise ValueError("The acquired catalog candidate changed before Design")
        plan.update(phase="acquisition", index=index, proposal=proposal["digest"])
    # The saved profile describes the family. A derived STL gets a fresh identity.
    inputs = {k: deepcopy(v) for k, v in constraints.items() if k not in FIELDS}
    inputs.update(
        geometry_type=request["geometry_id"],
        geometry_request=deepcopy(request),
        specimen_size_mm=deepcopy(request["specimen_size_mm"]),
    )
    receipt = resolve_agent_inputs(inputs, memory_root=root)
    meta["catalog_search_id"] = subject
    meta["orchestrator_design_contract"] = dict(
        **receipt,
        schema="orchestrator_design_contract.v1",
        run_id=state.run_id,
        contract_id=f"design-{state.run_id}-c{index:03d}",
        cycle_index=index,
        total_cycles=total,
        producer_agent="orchestrator_agent",
        consumer_agent="design_agent",
        phase="catalog_request",
        status="ready",
        source="design_workspace_input_contract",
        optimization=plan,
        bo_setup_binding=deepcopy(binding),
        catalog_domain=deepcopy(domain),
    )
    return inputs


def review_task(state, contract):
    """Do not acquire another design while a reserved LHS observation is missing."""
    from experiments.specimen_queue import outstanding_observations
    from orchestrator.cycle_progress import is_final_review

    if is_final_review(state):
        return "final_report"
    if not adaptive(contract):
        return "scheduled_design"
    if outstanding_observations(state):
        return "awaiting_observations"
    queue = state.run_metadata.get("specimen_pipeline") or {}
    count = queue.get("completed", state.loop_count) + 1
    if count < contract["optimization"]["initial_design_size"]:
        return "scheduled_design"
    return "propose_design"


def _acquisition(plan, index, rows, request):
    body = dict(
        schema="catalog_acquisition.v1",
        search_id=plan["search_id"],
        index=index,
        accepted=[r["digest"] for r in rows],
        value=request["parameters"][plan["parameter"]],
        request_sha256=request_sha256(request),
    )
    return dict(body, digest=fingerprint(body))


def validate(state, contract, spec):
    """Validate the admitted controls and coordinate at the analysis boundary."""
    meta = state.run_metadata
    binding = contract["bo_setup_binding"]
    domain = contract["catalog_domain"]
    plan = contract["optimization"]
    total = planned_cycles(state)
    index = state.loop_count + 1
    kind = plan["kind"]
    count = plan["initial_design_size"]
    key = domain["parameter"]
    request = spec["geometry_request"]
    controls = _controls(state, dict(initial_design_size=max(2, count)), domain, total, kind)
    subject = fingerprint([state.run_id, state.experiment_id, binding, total, controls])
    if (
        not is_catalog_domain(domain)
        or type(count) is not int
        or count < 1
        or binding != (meta.get("orchestrator_planning_boundary") or {}).get("bo_setup_binding")
        or binding.get("space_sha256") != fingerprint(domain)
        or binding.get("run_id") != state.run_id
        or subject != plan["search_id"]
        or subject != meta.get("catalog_search_id")
        or contract.get("geometry_candidates")
        or contract.get("geometry_request") != request
        or spec["source_fingerprint"] != domain["provider_sha256"]
    ):
        raise ValueError("Catalog approval or family no longer matches the admitted search")
    value = request["parameters"][key]
    if candidate(request, domain, kind, value) != request:
        raise ValueError("The catalog search coordinate changed")
    expected = dict(controls, search_id=subject, index=index)
    if index <= count:
        values = _initial_values(domain, kind, count, controls["seed"])
        expected.update(phase="initial_design", initial_values=values)
        if value != values[index - 1]:
            raise ValueError("This measurement does not match its assigned LHS coordinate")
    else:
        expected.update(phase="acquisition", proposal=plan["proposal"])
    if fingerprint(expected) != fingerprint(plan):
        raise ValueError("Changed catalog search controls")
    return dict(catalog_search_id=subject, variable=key, value=value, proposal=plan.get("proposal"))


def validate_rows(contract, rows):
    plan = contract["optimization"]
    domain = contract["catalog_domain"]
    key = domain["parameter"]
    count = plan["initial_design_size"]
    values = _initial_values(domain, plan["kind"], count, plan["seed"])
    seen = set()
    for pos, row in enumerate(rows, 1):
        ordinal = row["ordinal"]
        req = row["geometry_request"]
        value = row["parameters"][key]
        if (
            row.get("catalog_search_id") != plan["search_id"]
            or row.get("variable") != key
            or row.get("value") != value
            or value in seen
            or not 1 <= ordinal <= contract["total_cycles"]
            or row["parameters"] != req["parameters"]
            or row["request_sha256"] != request_sha256(req)
            or family_hash(req, key) != domain["family_sha256"]
            or not domain["bounds"][0] <= value <= domain["bounds"][1]
        ):
            raise ValueError("Inconsistent or repeated catalog search measurement")
        if ordinal <= count:
            if pos > count or value != values[ordinal - 1] or row.get("proposal") is not None:
                raise ValueError("The scheduled LHS coordinate changed")
        elif ordinal != pos or _acquisition(plan, ordinal, rows[: pos - 1], req)[
            "digest"
        ] != row.get("proposal"):
            raise ValueError("Acquisition does not belong to the accepted catalog measurements")
        seen.add(value)


async def acquire(contract, rows, *, optimization=None, cost_samples=None):
    import asyncio
    from learning.botorch_backend import propose_next

    domain = contract["catalog_domain"]
    plan = contract["optimization"]
    key = domain["parameter"]
    index = len(rows) + 1
    if index <= plan["initial_design_size"] or index > contract["total_cycles"]:
        raise ValueError("Acquisition requires the complete LHS and remaining budget")
    obs = [dict(parameters={key: r["value"]}, score=r["score"]) for r in rows]
    fit = await asyncio.to_thread(
        propose_next,
        parameter_space=_space(domain, plan["kind"]),
        observations=obs,
        acquisition=plan["acquisition"],
        objective_direction=rows[0]["direction"],
        random_seed=plan["seed"],
        kappa=plan["kappa"],
        num_restarts=plan["num_restarts"],
        raw_samples=plan["raw_samples"],
        optimizer_timeout_s=plan["optimizer_timeout_s"],
        optimization=optimization,
        cost_samples=cost_samples,
    )
    point = fit.candidate[key]
    request = candidate(contract["geometry_request"], domain, plan["kind"], point)
    if fit.backend_active != "botorch" or any(
        row["value"] == point or row["request_sha256"] == request_sha256(request) for row in rows
    ):
        raise ValueError("Optimizer did not return a distinct approved coordinate")
    proposal = _acquisition(plan, index, rows, request)
    selection = dict(
        candidate_id="geometry-" + proposal["request_sha256"][:16],
        parameters={key: point},
        geometry_request=request,
        posterior=fit.posterior,
        acquisition=fit.acquisition,
        rank=1,
        source="botorch",
    )
    if detail := fit.acquisition.get("cost_aware"):
        selection["cost_aware"] = detail
    return dict(
        backend_active=fit.backend_active,
        model=fit.model,
        acquisition=fit.acquisition,
        optimizer=fit.optimizer,
        projection=fit.projection,
        recommendation=selection,
        candidate_ranking=[selection],
        next_design_request=proposal,
    )
