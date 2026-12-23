"""Scientific accounting when a reviewed queue already owns the next physical work."""

from agents.base_agent import AgentResult


def record_pending(agent, state, settings, objective, observations, integrity, pending, run_root):
    """Publish a real observation without selecting a dependent point ahead of its data."""
    if not observations:
        return AgentResult(success=False, summary="A measured objective is required before advancing the queue",
                           data={"bo_result": {"ok": False, "failure_code": "BO_VALID_OBSERVATION_REQUIRED"}})
    decision = dict(status="completed", decision="awaiting_observations",
                    reason="Complete the already reserved specimens before selecting a new design.",
                    pending_specimens=pending, observation_ids=integrity["accepted_observation_ids"])
    artifacts = agent._write_artifacts(state, reasoning=decision, decision=decision,
                                       candidate_ranking=[], next_candidate={}, run_root=run_root)
    report = dict(ok=True, status="completed", tool="bo.agent", run_id=state.run_id,
                  experiment_id=state.experiment_id, optimization_phase=decision["decision"],
                  budget=settings["budget"], objective=objective, observation_integrity=integrity,
                  backend_active="none", parameter_space=settings["parameter_space"], recommendation={},
                  candidate_ranking=[], reasoning=decision, decision=decision, artifacts=artifacts)
    state.run_metadata["bo_agent"] = report
    return AgentResult(success=True, summary="Observation recorded. Awaiting already reserved specimens.",
                       data={"bo_result": report, "experiment_objective": objective})
