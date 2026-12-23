"""Bo runs: AX4LAB web interface."""

from __future__ import annotations

from dataclasses import replace

from agents.base_agent import AgentContext
from fastapi import Depends, FastAPI, HTTPException, Request
from agents.bo.agent import BOAgent
from orchestrator.state import Mode, Stage
from app.objective_requests import BOAgentRequest


def install_bo_runs(app: FastAPI, services):
    async def workspace_publication():
        # Both actions publish plots to the current session. Share admission
        # with planning so a second run cannot inherit an in-flight result.
        from app.live_conversation import idle
        owner = services.controller
        idle(owner)
        if (owner._state.is_paused or owner._test_scenario.active
                or owner._state.run_metadata.get("pending_specimen_input")):
            raise HTTPException(409, "An experiment is using this session. View its BO report in Live.")
        async with owner._planning_request_lock:
            yield

    @app.post("/api/bo/benchmark", dependencies=[Depends(workspace_publication)])
    async def post_bo_benchmark(req: BOAgentRequest, request: Request) -> dict[str, object]:
        """Run experiment.benchmark from BO Workspace without changing hardware state."""
        if req.llambo_study is not None:
            from experiments.llambo import propose
            try:
                proposal = await propose(req.llambo_study, services.controller._deps.agent_context)
            except (ValueError, RuntimeError, TimeoutError, OverflowError) as exc:
                raise HTTPException(409, str(exc) or "LLAMBO proposal timed out") from exc
            return {"ok": True, "warnings": [], "benchmark": {"ok": True, "strategies": {"llambo": proposal}}}
        settings, warnings = BOAgent.normalize_settings(req.model_dump())
        if settings["strategy"] == "multi_fidelity_bo":
            from experiments.multi_fidelity_strategy import is_sea_followup, is_sea_study
            scope = {}
            if (is_sea_study(req.multi_fidelity_study) or is_sea_followup(req.multi_fidelity_study)) and not services.DISCONNECTED_LAB_ENABLED:
                raise HTTPException(409, "Recorded SEA studies require the disconnected verification environment.")
            if is_sea_study(req.multi_fidelity_study):
                scope["current_test_run"] = services.controller._state.run_id if services.controller._state.mode == Mode.TEST else None
            if is_sea_followup(req.multi_fidelity_study):
                from app.sea_followup import benchmark_followup
                result = benchmark_followup(services.controller, request.app.state.design_workspace, req.multi_fidelity_study)
                accepted = result["ok"]
                trace = result["strategies"].get("multi_fidelity_bo", {})
                # Classify the outcome at the evidence boundary so a missing approval remains reviewable.
                recovered = accepted and trace.get("recovered")
                event = "bo.sea_proposal.recovered" if recovered else (
                    "bo.sea_observation.admitted" if accepted else "bo.sea_observation.held")
                message = "SEA proposal recovered from its receipt" if recovered else (
                    "SEA follow-up observation admitted" if accepted else result["failure"]["message"])
                await services.controller.emit_runtime_event(
                    event_type=event, message=message,
                    level="INFO" if accepted else "WARNING",
                    payload={"proposal_sha256": trace.get("parent_proposal_sha256"),
                             "route_digest": trace.get("additional_observation", {}).get("route_digest"),
                             "remaining_budget": trace.get("remaining_budget")})
                return {"ok": accepted, "warnings": warnings, "benchmark": result}
            result = services.controller._deps.agent_context.tools.call("experiment.benchmark", {
                "strategies": ["multi_fidelity_bo"], "bo_backend": req.bo_backend,
                "multi_fidelity_study": req.multi_fidelity_study, **scope})
            if scope.get("current_test_run"):
                from app.sea_design_review import record_proposal
                record_proposal(services.controller._state, req.multi_fidelity_study, result)
        else:
            objective = req.objective or {
                "objective_id": "bo-workspace-objective",
                "name": "Specimen printability and performance proxy",
                "metric_name": "objective_score",
                "direction": "maximize",
                "tags": ["bo", "workspace"],
            }
            strategies = ["random", "grid", "bo"] if settings["strategy"] == "mbo" else [settings["benchmark_strategy"]]
            result = services.controller._deps.agent_context.tools.call(
                "experiment.benchmark",
                {
                    "budget": settings["budget"],
                    "strategies": strategies,
                    "seed": settings["random_seed"],
                    "parameter_space": settings["parameter_space"],
                    "objective": objective,
                    "acquisition": settings["acquisition"],
                    "kappa": settings["kappa"],
                    "xi": settings["xi"],
                    "exploration_weight": settings["exploration_weight"],
                    "exploitation_weight": settings["exploitation_weight"],
                    "bo_backend": settings["bo_backend"],
                    "initial_sampler": settings["initial_sampler"],
                    "initial_design_size": settings["initial_design_size"],
                    "num_restarts": settings["num_restarts"],
                    "raw_samples": settings["raw_samples"],
                    "optimizer_timeout_s": settings["optimizer_timeout_s"],
                    "prior_evaluations": BOAgent._prior_evaluations_from_state(services.controller._state),
                    "request": {
                        "run_id": services.controller.snapshot()["state"]["run_id"],
                        "experiment_id": services.controller.snapshot()["state"]["experiment_id"],
                        "objective": objective,
                        "execution": {"mode": "virtual", "bridge": "virtual", "dry_run": True},
                        "metadata": {
                            "source": "bo_workspace",
                            "acquisition": settings["acquisition"],
                            "kappa": settings["kappa"],
                            "xi": settings["xi"],
                            "exploration_weight": settings["exploration_weight"],
                            "exploitation_weight": settings["exploitation_weight"],
                            "bo_backend": settings["bo_backend"],
                        },
                    },
                },
            )
        strategies_payload = result.get("strategies") if isinstance(result.get("strategies"), dict) else {}
        for strategy_payload in strategies_payload.values():
            if not isinstance(strategy_payload, dict):
                continue
            for trace_item in strategy_payload.get("surrogate_trace", []):
                if isinstance(trace_item, dict) and isinstance(trace_item.get("lhs_visualization"), dict):
                    await services.controller.emit_lhs_visualization(trace_item["lhs_visualization"], source="bo_workspace_benchmark")
                if isinstance(trace_item, dict) and isinstance(trace_item.get("visualization"), dict):
                    await services.controller.emit_bo_visualization(trace_item["visualization"], source="bo_workspace_benchmark")
        await services.controller.emit_workspace_result(
            workspace="bo",
            tool="experiment.benchmark",
            result=result,
            stage=Stage.BO,
            module_id="bo",
            agent="bo_agent",
            workflow="benchmark",
        )
        return {"ok": bool(result.get("ok", False)), "warnings": warnings, "benchmark": result}

    @app.post("/api/bo/run", dependencies=[Depends(workspace_publication)])
    async def post_bo_run(req: BOAgentRequest) -> dict[str, object]:
        """Run the registered BO decision path and store its governed proposal."""
        if req.llambo_study is not None:
            raise HTTPException(409, "Use the BO Workspace proposal action for LLAMBO.")
        # A manual comparison may read the latest observations. Its mode,
        # settings and next design belong to the workspace result.
        owner = services.controller
        original = owner._state
        def scope():
            return (original.run_id, original.experiment_id, original.loop_count, original.active_session_id,
                    original.stage, original.mode, original.is_paused, original.stop_requested,
                    original.safe_stop_requested, original.emergency_stop_requested)
        initial = scope()
        state = original.model_copy(deep=True)
        if req.strategy.strip().lower() != "multi_fidelity_bo" and req.mode in {"test", "live", "replay"}:
            state.mode = Mode(req.mode)
        base = owner._deps.agent_context
        def current():
            if services.controller is not owner or owner._state is not original or scope() != initial:
                return None
            if isinstance(base, AgentContext) and base.owner_current_state and base.owner_current_state() is not original:
                return None
            return state
        ctx = replace(base, owner_current_state=current) if isinstance(base, AgentContext) else base
        agent = owner._deps.agent_registry.get("bo_agent")
        result = await agent.run_with_settings(state, ctx, req.model_dump())
        if current() is None:
            raise HTTPException(409, "The experiment changed during the BO calculation. Refresh the workspace.")
        workspace_result = {"ok": bool(result.success), "summary": result.summary, "data": result.data}
        bo_result = result.data.get("bo_result") if isinstance(result.data.get("bo_result"), dict) else {}
        if isinstance(bo_result.get("lhs_visualization"), dict) and bo_result["lhs_visualization"]:
            await services.controller.emit_lhs_visualization(bo_result["lhs_visualization"], source="bo_workspace_agent")
        if isinstance(bo_result.get("visualization"), dict) and bo_result["visualization"]:
            await services.controller.emit_bo_visualization(bo_result["visualization"], source="bo_workspace_agent")
        await services.controller.emit_workspace_result(
            workspace="bo",
            tool="bo_agent.run_with_settings",
            result=workspace_result,
            stage=Stage.BO,
            module_id="bo",
            agent="bo_agent",
            workflow="bo_agent_run",
            node_event=True,
        )
        return {
            "ok": bool(result.success),
            "summary": result.summary,
            "data": result.data,
            "snapshot": services.controller.snapshot(),
        }
