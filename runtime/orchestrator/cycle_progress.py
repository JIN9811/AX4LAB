"""Count completed experiment cycles, not Guardian review attempts."""


def planned_cycles(state):
    """The admitted run owns its cycle count. Unbound work has no inferred limit."""
    contract = state.run_metadata.get("planning_cycle_contract")
    if not isinstance(contract, dict) or contract.get("schema") != "planning_cycle_contract.v1":
        return None
    total = contract.get("total_cycles")
    return total if type(total) is int and total > 0 else None


def is_final_review(state):
    """Before Guardian accounting, use accepted queue progress, never printer order."""
    total = planned_cycles(state)
    pipeline = state.run_metadata.get("specimen_pipeline") or {}
    completed = pipeline.get("completed", state.loop_count)
    return total is not None and type(completed) is int and completed + 1 == total


def after_guardian(state, configured, decision):
    """Resolve the return edge after a completed review, also on checkpoint replay."""
    total = planned_cycles(state)
    if (decision == "continue" and configured == "design"
            and total is not None and state.loop_count >= total):
        return "complete"
    return configured


def record_guardian_completion(state):
    before = state.loop_count
    context = state.run_metadata.get("_planning_resume_context") or {}
    cycle = context.get("cycle_index")
    current = state.current_experiment_spec or {}
    saved = context.get("current_spec") or {}
    if (context.get("kind") == "planning_cycle_series"
            and context.get("phase") == "tail"
            and isinstance(cycle, int) and not isinstance(cycle, bool) and cycle > 0
            and current.get("specimen_id")
            and saved.get("specimen_id") == current["specimen_id"]):
        # Re-running Guardian for this specimen completes the same cycle again.
        # The series index is authoritative, including after legacy count drift.
        pipeline = state.run_metadata.get("specimen_pipeline")
        state.loop_count = pipeline["completed"] + 1 if pipeline else cycle
    else:
        state.loop_count += 1
    observation = state.run_metadata.get("guardian_health_observation")
    if isinstance(observation, dict) and observation.get("loop_id") == before:
        observation["completed_cycle"] = state.loop_count
    # Queue ordinals can complete in reverse order. Its acceptance transaction,
    # not a Guardian invocation, owns the retry boundary.
    if not state.run_metadata.get("specimen_pipeline") and state.loop_count > before and state.retry_counters:
        # Archive only at a genuine boundary. A held handoff or Guardian
        # recheck within the same cycle must never replenish its budget.
        history = state.run_metadata.setdefault("completed_cycle_retries", {})
        history[str(state.loop_count)] = dict(state.retry_counters)
        state.retry_counters.clear()
