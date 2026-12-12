"""Bounded execution of a pinned task through the registered bridge tools."""
import asyncio

from orchestrator.state import Mode


def binding(spec):
    if "mtc_task" in spec:
        item = spec["mtc_task"]
        return dict(item) if isinstance(item, dict) else {}
    if "robot_task_id" in spec and spec["robot_task_id"] not in ("transfer_to_utm", "clear_utm_to_disposal"):
        return {"task_id": spec["robot_task_id"], "revision": spec.get("robot_task_revision"),
                "target": spec.get("robot_target"), "mode": spec.get("robot_task_mode")}
    return None


def payload_for(state, task, specimen, observation):
    spec = state.current_experiment_spec
    policy = spec.get("execution_policy") or {}
    preflight = isinstance(policy, dict) and str(policy.get("manipulation", "")).strip().lower() == "preflight_only"
    specimen_id = specimen.get("specimen_id") or spec.get("specimen_id")
    context = {"run_id": state.run_id, "experiment_id": state.experiment_id, "specimen_id": specimen_id,
               "loop_id": f"loop-{state.loop_count}"}
    if job := specimen.get("print_job_id") or spec.get("print_job_id"):
        context["print_job_id"] = job
    return {"task_id": task.get("task_id"), "mtc_task": task, "research": context,
            "specimen": {**specimen, "specimen_id": specimen_id}, "observation": observation,
            "session_id": f"{state.run_id}-{state.loop_count}-{task.get('task_id')}",
            "profile_id": spec.get("lerobot_profile_id") or "mtc",
            "policy_type": "saved_mtc", "policy_backend": "task_console", "terminal_pose": "task_defined",
            "task_instruction": spec.get("manipulation_task") or task.get("task_id"),
            "source_location": spec.get("source_location"), "target_location": spec.get("target_location"),
            "runtime_mode": state.mode.value, "confirm_live_execute": spec.get("confirm_live_execute") is True,
            "dry_run": preflight or spec.get("dry_run", False) is not False}


def report(response, packet, payload):
    """Saved task reports contain observed events only, never placeholder motion or quality metrics."""
    return {"schema": "manipulation_agent_report.v1", "status": response.get("status", "unavailable"),
            "execution_brief": {"run_id": packet["run_id"], "robot_run_id": response.get("robot_run_id"),
                                "task": payload["task_id"], "target_object": packet.get("specimen_id"),
                                "executor": "saved_mtc", "start_time": response.get("started_at"),
                                "end_time": response.get("finished_at")},
            "mtc_task": payload["mtc_task"], "measurements": response.get("measurements", {}),
            "node_states": response.get("node_states", {}), "simulated": response.get("simulated"),
            "plan_only": response.get("plan_only"), "handoff_status": packet["handoff_status"]}


def blockers(state, payload):
    from device_bridges.lerobot.saved_runs import Binding, Research
    try:
        task = Binding.model_validate(payload["mtc_task"])
        context = Research.model_validate(payload["research"])
    except ValueError:
        return ["saved_task_revision_target_mode_and_specimen_required"]
    if state.current_experiment_spec.get("specimen_id", context.specimen_id) != context.specimen_id:
        return ["specimen_identity_mismatch"]
    if state.mode == Mode.REPLAY:
        return ["replay_cannot_start_tasks"]
    if task.target == "physical" and task.mode == "planning":
        if state.mode != Mode.LIVE or not payload["confirm_live_execute"]:
            return ["confirmed_live_execution_required"]
    elif state.mode != Mode.TEST or (task.target == "isaac" and task.mode != "planning"):
        return ["simulation_requires_test_mode_and_matching_target"]
    return []


async def execute(agent, state, ctx, payload):
    """Issue one start. Poll only the returned run. A lost acknowledgement never replays it."""
    from .decision import _stopped
    request = {k: payload[k] for k in ("mtc_task", "research", "runtime_mode", "confirm_live_execute", "dry_run")}
    if _stopped(state):
        return {"ok": False, "failure_code": "STOP_REQUESTED"}
    if payload["dry_run"]:
        raise ValueError("Preflight cannot start a saved task")
    previous = state.run_metadata.get("mtc_execution") or {}
    same_task = previous.get("research") == request["research"] and previous.get("mtc_task") == request["mtc_task"]
    run_id = previous.get("robot_run_id") if same_task else None
    if same_task and not run_id:
        return {"ok": False, "status": "UNKNOWN", "failure_code": "MTC_STATUS_REVIEW_REQUIRED"}
    if run_id:
        request["robot_run_id"] = run_id
    record = state.run_metadata["mtc_execution"] = {**request, "status": "UNKNOWN"}
    cancel_sent = bool(run_id and previous.get("status") == "CANCELING")
    try:
        action = "status" if run_id else "start"
        result = await agent._call_tool(ctx, "lerobot.manipulation." + action, dict(request))
        run_id = run_id or result.get("robot_run_id")
        if run_id:
            request["robot_run_id"] = record["robot_run_id"] = run_id
        record.update(receipt=result, status=result.get("status", "UNKNOWN"))
        while result.get("ok") and run_id and result.get("status") in ("STARTING", "RUNNING", "CANCELING", "PAUSED"):
            cancel_sent |= result.get("status") == "CANCELING"
            await asyncio.sleep(0.5)
            cancel = not cancel_sent and _stopped(state)
            cancel_sent |= cancel
            result = await agent._call_tool(ctx, "lerobot.manipulation.cancel" if cancel else "lerobot.manipulation.status", request)
            record.update(receipt=result, status=result.get("status", "UNKNOWN"))
    except asyncio.CancelledError:
        record["status"] = "UNKNOWN"
        if run_id and not cancel_sent:
            try:
                receipt = await asyncio.wait_for(agent._call_tool(ctx, "lerobot.manipulation.cancel", request), 2)
                record.update(receipt=receipt, status=receipt.get("status", "UNKNOWN"))
            except Exception as exc:
                record["cancel_error"] = type(exc).__name__
        raise
    success = bool(result.get("ok") and run_id and result.get("status") == "SUCCEEDED" and
                   not result.get("plan_only") and not cancel_sent and not _stopped(state))
    return {**result, "ok": success, "robot_run_id": run_id, "mtc_task": request["mtc_task"],
            "research": request["research"], "strategy": "saved_mtc", "workflow": "saved_mtc",
            "tool": "lerobot.manipulation.start", "session_id": payload["session_id"],
            "simulated": state.mode == Mode.TEST,
            "execution_evidence": {"required": True, "observed": success, "robot_run_id": run_id},
            **({} if success else {"failure_code": result.get("failure_code") or (
                "MTC_PLAN_ONLY" if result.get("plan_only") else "MTC_EXECUTION_INCOMPLETE")})}
