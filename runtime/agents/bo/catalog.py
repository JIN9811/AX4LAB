"""Assess reviewed catalog designs and fit only a separately approved search domain."""

import re
from copy import deepcopy

from agents.base_agent import AgentResult
from agents.bo import catalog_search as search
from learning.bo_cost import run_cost_options
from orchestrator.approval_binding import fingerprint
from orchestrator.cycle_progress import planned_cycles
from orchestrator.state import Mode
from workspaces.design.engine import request_sha256


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _design(state, spec, contract):
    request = spec.get("geometry_request") or {}
    ordinal = state.loop_count + 1
    if (
        contract.get("schema") != "orchestrator_design_contract.v1"
        or contract.get("phase") != "catalog_request"
        or contract.get("status") != "ready"
        or contract.get("run_id") != state.run_id
        or contract.get("source") != "design_workspace_input_contract"
        or (
            not search.adaptive(contract)
            and contract.get("optimization")
            != {"status": "not_requested", "scope": "fixed_catalog_geometry"}
        )
        or contract.get("cycle_index") != ordinal
        or contract.get("total_cycles") != planned_cycles(state)
        or not 1 <= ordinal <= (planned_cycles(state) or 0)
        or spec.get("existing_specimen")
        or spec.get("geometry_role") == "reference_only"
        or not request
        or request.get("quality") != "final"
        or request
        not in [contract.get("geometry_request"), *contract.get("geometry_candidates", [])]
        or request.get("geometry_id") != spec.get("geometry_type")
        or request.get("specimen_size_mm") != spec.get("specimen_size_mm")
    ):
        raise ValueError("The reviewed catalog design does not match this experiment.")
    actual = request_sha256(request)
    receipt = spec.get("geometry_receipt") or {}
    identity = receipt.get("identity") or {}
    stl = ((receipt.get("artifacts") or {}).get("stl") or {}).get("sha256")
    if (
        receipt.get("schema") != "ax4lab.geometry_receipt.v1"
        or receipt.get("ok") is not True
        or receipt.get("final_geometry_valid") is not True
        or receipt.get("quality") != "final"
        or receipt.get("request") != request
        or receipt.get("request_sha256") != actual
        or spec.get("candidate_fingerprint") != actual
        or not _digest(stl)
        or not _digest(spec.get("source_fingerprint"))
        or receipt.get("source_fingerprint") != spec["source_fingerprint"]
        or identity.get("run_id") != state.run_id
        or identity.get("experiment_id") != state.experiment_id
        or not spec.get("candidate_id")
        or not spec.get("specimen_id")
        or any(identity.get(key) != spec[key] for key in ("specimen_id", "candidate_id"))
    ):
        raise ValueError("The final design receipt is missing or belongs to a different specimen.")
    coordinates = search.validate(state, contract, spec) if search.adaptive(contract) else {}
    return dict(
        **coordinates,
        ordinal=ordinal,
        run_id=state.run_id,
        experiment_id=state.experiment_id,
        specimen_id=spec["specimen_id"],
        design_candidate_id=spec["candidate_id"],
        geometry_type=request["geometry_id"],
        request_sha256=actual,
        stl_sha256=stl,
        geometry_request=deepcopy(request),
        parameters=deepcopy(request["parameters"]),
    )


def _current(agent, state, objective, priors):
    meta = state.run_metadata
    spec = state.current_experiment_spec or {}
    row = _design(state, spec, meta["orchestrator_design_contract"])
    analysis = state.latest_analysis or {}
    handoff = analysis.get("bo_handoff") or {}
    declared = handoff.get("objective") or {}
    metric = objective["metric_name"]
    binding = str(objective.get("objective_hash") or "")
    valid, _ = agent.objective_observations(priors, objective_hash=binding, mode=state.mode)
    matching = [
        v
        for v in valid
        if v.get("observation_id") == handoff.get("observation_id")
        and v.get("candidate_id") == row["specimen_id"]
        and v.get("metric_name") == metric
        and v.get("source") == handoff.get("schema_version")
    ]
    quality = analysis.get("quality_gate") or {}
    if (
        len(matching) != 1
        or analysis.get("ok") is not True
        or quality.get("ok_for_metrics" if binding else "ok_for_bo") is not True
        or handoff.get("ok_for_bo") is not True
        or handoff.get("feasible") is not True
        or handoff.get("schema_version") != "analysis_bo_handoff_v2"
        or not handoff.get("observation_id")
        or handoff.get("trust_gate") not in {"allow_bo", "allow_physical"}
        or handoff.get("fidelity") != matching[0]["fidelity"]
        or declared.get("objective_id") != objective.get("objective_id")
        or declared.get("direction") != objective["direction"]
        or handoff.get("candidate_id") != row["specimen_id"]
        or handoff.get("run_id") != state.run_id
        or handoff.get("experiment_id") != state.experiment_id
        or (handoff.get("parameters") or {}).get("geometry_request") != row["geometry_request"]
    ):
        raise ValueError("A matching catalog measurement and analysis handoff are required.")
    observed = matching[0]
    if (
        not observed.get("unit")
        or objective.get("unit")
        and observed["unit"] != objective["unit"]
        or observed["score"] != analysis.get("objective_score")
        or not binding
        and observed["score"] != (analysis.get("utm_metrics") or {}).get(metric)
    ):
        raise ValueError("The measured value or unit disagrees with the analysis.")
    source = analysis.get("source") or {}
    equipment = meta.get("equipment_handoff") or {}
    if state.mode == Mode.LIVE or observed["fidelity"] in {"measured", "utm_high"}:
        if (
            equipment.get("validated") is not True
            or equipment.get("run_id") != state.run_id
            or equipment.get("specimen_id") != row["specimen_id"]
            or equipment.get("loop_id") != state.loop_count
            or not _digest(equipment.get("sha256"))
            or equipment["sha256"] != (source.get("fingerprint") or {}).get("sha256")
            or equipment.get("path") != source.get("path")
            or not source.get("path")
            or source["path"] not in observed["provenance_refs"]
        ):
            raise ValueError("The raw measurement is missing or belongs to a different specimen.")
        row.update(source=source["path"], sha256=equipment["sha256"])
    row.update(
        {
            key: observed[key]
            for key in (
                "observation_id",
                "candidate_id",
                "metric_name",
                "unit",
                "score",
                "fidelity",
            )
        }
    )
    row.update(
        objective_id=objective["objective_id"],
        objective_hash=binding,
        direction=objective.get("score_direction") or objective["direction"],
    )
    row["digest"] = fingerprint(row)
    return row


def _records(state, current):
    """Only accepted queue transactions can supply an earlier physical result."""
    queue = state.run_metadata.get("specimen_pipeline") or {}
    if queue:
        items = queue["items"]
        active = [(r["ordinal"], r["specimen_id"]) for r in items if r["status"] == "testing"]
        if queue["limit"] != planned_cycles(state) or active != [
            (current["ordinal"], current["specimen_id"])
        ]:
            raise ValueError("Catalog queue and current test disagree.")
        prior = sorted(
            (r for r in items if r["status"] == "accepted"), key=lambda r: r["accepted_order"]
        )
        if len(prior) != queue["completed"]:
            raise ValueError("Incomplete catalog queue history.")
        rows = []
        for index, item in enumerate(prior, 1):
            obs = item["catalog_observation"]
            if (
                item["accepted_order"] != index
                or item["ordinal"] != obs["ordinal"]
                or item["specimen_id"] != obs["specimen_id"]
            ):
                raise ValueError("Catalog queue observation mismatch.")
            rows.append(obs)
    else:
        if planned_cycles(state) != 1 and state.mode == Mode.LIVE:
            raise ValueError("A reviewed queue is required for a live catalog series.")
        rows = state.run_metadata.get("catalog_observations", [])[: state.loop_count]
        if len(rows) != state.loop_count:
            raise ValueError("Incomplete catalog history.")
    rows = [*rows, current]
    for row in rows:
        if row["digest"] != fingerprint({k: v for k, v in row.items() if k != "digest"}) or any(
            row[k] != current[k]
            for k in (
                "run_id",
                "experiment_id",
                "metric_name",
                "unit",
                "objective_id",
                "objective_hash",
                "direction",
                "fidelity",
            )
        ):
            raise ValueError("Mixed or changed catalog evidence.")
    for key in ("ordinal", "specimen_id", "observation_id", "sha256"):
        if key in current and len({r[key] for r in rows}) != len(rows):
            raise ValueError("Duplicate catalog observation.")
    if current.get("catalog_search_id"):
        search.validate_rows(state.run_metadata["orchestrator_design_contract"], rows)
    elif any(row.get("catalog_search_id") for row in rows):
        raise ValueError("Catalog search evidence cannot enter a fixed series")
    return rows


async def assess_catalog(agent, state, objective, priors, *, run_root, history=None):
    try:
        current = _current(agent, state, objective, priors)
        rows = _records(state, current)
        contract = state.run_metadata["orchestrator_design_contract"]
        adaptive = search.adaptive(contract)
        phase = search.review_task(state, contract)
        fit = {}
        if phase == "propose_design":
            costs = run_cost_options(state)
            source = fingerprint([contract, rows, state.run_metadata.get("specimen_pipeline"), costs])
            fit = await search.acquire(deepcopy(contract), deepcopy(rows), **costs)
            live = state.run_metadata["orchestrator_design_contract"]
            review = _records(state, _current(agent, state, objective, priors))
            if (
                source != fingerprint([live, review, state.run_metadata.get("specimen_pipeline"), run_cost_options(state)])
                or search.review_task(state, live) != phase
            ):
                raise ValueError("Catalog measurements or setup changed during optimization")
    except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError) as exc:
        from learning.botorch_backend import BoTorchBackendError

        code = (
            exc.failure_code
            if isinstance(exc, BoTorchBackendError)
            else "BO_CATALOG_EVIDENCE_INVALID"
        )
        return AgentResult(
            success=False,
            summary=f"Catalog assessment blocked: {exc}",
            data={
                "bo_result": {
                    "ok": False,
                    "failure_code": code,
                    "objective": objective,
                }
            },
        )
    reason = {
        "final_report": "All reviewed catalog specimens measured.",
        "scheduled_design": "Continue the reviewed catalog schedule after clearance.",
        "awaiting_observations": "Wait for the scheduled catalog measurements before fitting.",
        "propose_design": "Select the next approved catalog coordinate from measured outcomes.",
    }[phase]
    from experiments.specimen_queue import outstanding_observations

    best = (min if current["direction"] == "minimize" else max)(rows, key=lambda r: r["score"])
    decision = dict(
        status="completed",
        decision=phase,
        reason=reason,
        assessment="catalog_measurements",
        pending_specimens=outstanding_observations(state),
        **({"optimization": deepcopy(contract["optimization"])} if adaptive else {}),
        **fit,
        observation=current,
        observations=rows,
        best_observation=best,
    )
    integrity = dict(
        accepted_count=len(rows),
        accepted_observation_ids=[r["observation_id"] for r in rows],
        rejected_count=0,
        rejected=[],
        objective_hash=current["objective_hash"],
    )
    artifacts = agent._write_artifacts(
        state,
        reasoning=decision,
        decision=decision,
        candidate_ranking=fit.get("candidate_ranking", []),
        next_candidate=fit.get("next_design_request", {}),
        run_root=run_root,
    )
    report = dict(
        ok=True,
        tool="bo.agent",
        status="completed",
        run_id=state.run_id,
        experiment_id=state.experiment_id,
        optimization_phase=phase,
        budget=planned_cycles(state),
        strategy="bo" if adaptive else "scheduled_design",
        objective=dict(objective, unit=current["unit"]),
        parameter_space=deepcopy(contract["catalog_domain"]) if adaptive else {},
        backend_active="none",
        model={},
        recommendation={},
        next_design_request={},
        candidate_ranking=[],
        decision=decision,
        reasoning={k: decision[k] for k in ("status", "decision", "reason", "assessment")},
        observation_integrity=integrity,
        catalog_observation=current,
        observations=rows,
        best_observation=best,
        artifacts=artifacts,
    )
    if history:
        report["knowledge_context"] = {"experiment_history": history}
    if adaptive:
        report["catalog_search"] = deepcopy(contract["optimization"])
    if fit:
        report.update(fit)
        state.run_metadata["next_design_request"] = deepcopy(fit["next_design_request"])
    state.run_metadata["bo_agent"] = report
    if not state.run_metadata.get("specimen_pipeline") and state.mode == Mode.TEST:
        state.run_metadata["catalog_observations"] = deepcopy(rows)
    return AgentResult(
        success=True, summary=reason, data={"bo_result": report, "experiment_objective": objective}
    )
