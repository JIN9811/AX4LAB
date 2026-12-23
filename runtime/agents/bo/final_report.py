"""Read-only final BO assessment; never proposes or schedules another specimen."""
from __future__ import annotations

import asyncio
from copy import deepcopy

from agents.base_agent import AgentResult
from experiments.benchmark import _botorch_observations, _observation_trace
from experiments.bo_visualization import build_bo_visualization
from learning.bo_parameter_space import BOParameterSpace
from learning.botorch_backend import BoTorchBackendError, propose_next


async def finalize_bo(agent, state, settings, objective, priors, integrity, knowledge, *, run_root=None):
    space = BOParameterSpace.from_mapping(settings["parameter_space"])
    observations = _botorch_observations({"prior_evaluations": priors}, space)
    if not observations:
        report = {"ok": False, "optimization_phase": "final_report",
            "failure_code": "BO_VALID_OBSERVATION_REQUIRED", "objective": objective,
            "observation_integrity": integrity}
        state.run_metadata["bo_agent"] = report
        return AgentResult(success=False, summary="Final BO assessment requires measured evidence",
                           data={"bo_result": report})
    visualization, model, warnings = {}, {}, []
    score_direction = objective.get("score_direction") or objective.get("direction", "maximize")
    try:
        proposal = await asyncio.to_thread(propose_next, parameter_space=space,
            observations=observations, acquisition=settings["acquisition"],
            objective_direction=score_direction,
            random_seed=settings["random_seed"], kappa=settings["kappa"], report_only=True)
    except BoTorchBackendError as exc:
        if exc.failure_code not in {"BOTORCH_INSUFFICIENT_OBSERVATIONS", "BOTORCH_PARAMETER_SPACE_FIXED"}:
            report = {**exc.to_dict(), "optimization_phase": "final_report", "objective": objective}
            state.run_metadata["bo_agent"] = report
            return AgentResult(success=False, summary="Final BO model update failed", data={"bo_result": report})
        # A one-experiment/fixed-design run may finish without claiming a GP fit.
        warnings.append(str(exc))
    else:
        model = proposal.model
        trace = {"step": state.loop_count + 1, "phase": "final_report", "selected": {},
            "candidates": [], "evaluated_points": _observation_trace(observations),
            "backend_active": "botorch", "model": model, "optimizer": proposal.optimizer,
            "acquisition_parameters": proposal.acquisition,
            "acquisition_class": proposal.acquisition["class"], "projection": proposal.projection}
        visualization = build_bo_visualization(run_id=state.run_id, objective={**objective, "direction": score_direction},
            parameter_space=settings["parameter_space"], trace=trace)
    best = (min if score_direction == "minimize" else max)(
        observations, key=lambda row: row["score"], default={})
    return await _publish_final(agent, state, settings, objective, integrity, knowledge, best,
                                visualization, model, warnings, run_root=run_root)


async def _publish_final(agent, state, settings, objective, integrity, knowledge, best,
                         visualization, model, warnings, *, run_root, supplied=False):
    decision = {"status": "completed", "decision": "final_report",
                "reason": "Approved experiment count reached; no further candidate requested."}
    if supplied:
        decision.update(reason="Supplied specimen measured. Optimization was not requested.",
                        assessment="measurement_only", observation=best)
        from agents.bo.design_only import design_only_request
        try:
            proposal = await asyncio.to_thread(design_only_request, agent, state, best)
        except (KeyError, ValueError, TypeError, OSError) as exc:
            warnings.append(f"Design-only request unavailable: {exc}")
        else:
            if proposal:
                decision.update(design_only=proposal,
                                reason="Supplied part measured. Independent initial design for review only.")
    artifacts = agent._write_artifacts(state, reasoning=decision, decision=decision,
                                      candidate_ranking=[], next_candidate={}, run_root=run_root)
    if visualization:
        from reporting.bo_visualization_artifacts import write_bo_visualization_artifacts
        plots = await asyncio.to_thread(write_bo_visualization_artifacts,
                                       visualization, (agent._artifact_dir(state, run_root=run_root)
                                                       if run_root is not None else agent._artifact_dir(state)))
        artifacts.update({item["name"]: item["path"] for item in plots})
    report = {"ok": True, "tool": "bo.agent", "status": "completed", "run_id": state.run_id,
        "experiment_id": state.experiment_id, "optimization_phase": "final_report",
        "budget": settings["budget"], "strategy": settings["strategy"],
        "acquisition": settings["acquisition"], "objective": objective,
        "parameter_space": settings["parameter_space"], "backend_active": "botorch" if model else "none",
        "model": model, "recommendation": {}, "next_design_request": {},
        "candidate_pool": [], "candidate_ranking": [], "decision": decision, "reasoning": decision,
        "best_observation": best, "observation_integrity": integrity,
        "knowledge_context": knowledge, "visualization": visualization,
        "visualization_steps": [{"step": state.loop_count + 1}] if visualization else [],
        "artifacts": artifacts, "warnings": warnings}
    state.run_metadata["bo_settings"] = deepcopy(settings)
    state.run_metadata["bo_agent"] = report
    return AgentResult(success=True, summary="Final BO assessment complete; no next experiment",
                       data={"bo_result": report, "experiment_objective": objective})


async def supplied_specimen_report(agent, state, settings, objective, priors, knowledge, *, run_root):
    """Report a single UTM observation without imputing a supplied part's geometry."""
    meta, spec, analysis = state.run_metadata, state.current_experiment_spec, state.latest_analysis
    contract = meta.get("orchestrator_design_contract") or {}
    cycle = meta.get("planning_cycle_contract") or {}
    equipment = meta.get("equipment_handoff") or {}
    handoff = analysis.get("bo_handoff") or {}
    source = analysis.get("source") or {}
    specimen = spec.get("specimen_id")
    metric = objective["metric_name"]
    accepted, _ = agent.objective_observations(
        priors, objective_hash=str(objective.get("objective_hash") or ""), mode=state.mode)
    observed = [row for row in accepted if row.get("observation_id") == handoff.get("observation_id")
                and row.get("candidate_id") == specimen and row.get("metric_name") == metric
                and row.get("source") == handoff.get("schema_version")]
    valid_plan = (
        cycle.get("schema") == "planning_cycle_contract.v1" and cycle.get("mode") == "live"
        and type(cycle.get("total_cycles")) is int and cycle["total_cycles"] == 1 and state.loop_count == 0
        and contract.get("schema") == "orchestrator_design_contract.v1"
        and contract.get("run_id") == state.run_id and contract.get("status") == "ready"
        and contract.get("phase") == "existing_specimen" and contract.get("cycle_index") == 1
        and contract.get("total_cycles") == 1 and not meta.get("specimen_pipeline")
        and (contract.get("optimization") or {}).get("status") == "not_requested"
        and spec.get("existing_specimen") is True and spec.get("test_type") == "compression"
        and contract.get("geometry_role") == spec.get("geometry_role") == "reference_only"
        and contract.get("specimen_size_mm") == spec.get("specimen_size_mm") and specimen)
    valid_measurement = (
        len(observed) == 1 and analysis.get("ok") is True
        and (analysis.get("quality_gate") or {}).get("ok_for_bo") is True
        and handoff.get("ok_for_bo") is True and handoff.get("observation_id")
        and handoff.get("schema_version") == "analysis_bo_handoff_v2"
        and handoff.get("feasible") is True and handoff.get("fidelity") == observed[0]["fidelity"]
        and handoff.get("trust_gate") not in {"block", "calibrate_only"}
        and (handoff.get("objective") or {}).get("objective_id") == objective["objective_id"]
        and handoff.get("candidate_id") == equipment.get("specimen_id") == specimen
        and handoff.get("run_id") == equipment.get("run_id") == state.run_id
        and handoff.get("experiment_id") == state.experiment_id
        and equipment.get("loop_id") == state.loop_count and equipment.get("validated") is True
        and equipment.get("sha256") and equipment["sha256"] == (source.get("fingerprint") or {}).get("sha256")
        and equipment.get("path") == source.get("path") and source.get("path") in observed[0]["provenance_refs"]
        and observed[0]["score"] == analysis.get("objective_score")
        and (objective.get("objective_hash") or observed[0]["score"] == (analysis.get("utm_metrics") or {}).get(metric)))
    if not valid_plan or not valid_measurement:
        failure = "BO_SUPPLIED_SPECIMEN_CONTRACT_INVALID" if not valid_plan else "BO_VALID_OBSERVATION_REQUIRED"
        return AgentResult(success=False, summary="Supplied specimen report requires a matching plan and measurement",
                           data={"bo_result": {"ok": False, "failure_code": failure, "objective": objective}})
    row = observed[0]
    best = {k: row[k] for k in ("candidate_id", "observation_id", "metric_name", "score", "unit", "fidelity")}
    best.update(parameters={}, source=source["path"], sha256=equipment["sha256"],
                run_id=state.run_id, experiment_id=state.experiment_id, specimen_id=specimen)
    integrity = dict(accepted_count=1, accepted_observation_ids=[best["observation_id"]],
                     rejected_count=0, rejected=[], objective_hash=objective.get("objective_hash", ""))
    return await _publish_final(agent, state, dict(settings, parameter_space={}),
                                dict(objective, unit=row["unit"]), integrity, knowledge,
                                best, {}, {}, [], run_root=run_root, supplied=True)
