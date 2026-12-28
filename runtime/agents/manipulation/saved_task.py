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
    reviewed = spec.get("workcell_transfer_review") or {}
    transfer_confirmed = bool(
        state.mode == Mode.LIVE and isinstance(reviewed, dict) and reviewed
        and reviewed.get("task") == task == spec.get("mtc_task")
        and reviewed.get("run_id") == state.run_id
        and reviewed.get("specimen_id") == specimen_id == spec.get("specimen_id")
        and reviewed.get("size") == spec.get("specimen_size_mm"))
    context = {"run_id": state.run_id, "experiment_id": state.experiment_id, "specimen_id": specimen_id,
               "loop_id": f"loop-{state.loop_count}"}
    from experiments.transfer_mass import job_id
    if job := job_id(specimen) or job_id(state.run_metadata.get("specimen_result") or {}) or spec.get("print_job_id"):
        context["print_job_id"] = job
    from .scene_attempt import active
    review = active(state)
    session = f"{state.run_id}-{state.loop_count}-{task.get('task_id')}"
    if review is not None:
        session = review['session'] + '-' + review['approval']
    return {"task_id": task.get("task_id"), "mtc_task": task, "research": context,
            "specimen": {**specimen, "specimen_id": specimen_id}, "observation": observation,
            "session_id": session,
            "profile_id": spec.get("lerobot_profile_id") or "mtc",
            "policy_type": "saved_mtc", "policy_backend": "task_console", "terminal_pose": "task_defined",
            "task_instruction": spec.get("manipulation_task") or spec.get("task_instruction") or task.get("task_id"),
            "source_location": spec.get("source_location"), "target_location": spec.get("target_location"),
            "runtime_mode": state.mode.value,
            "confirm_live_execute": transfer_confirmed if reviewed else spec.get("confirm_live_execute") is True,
            "dry_run": preflight or spec.get("dry_run", False) is not False}


def placement_context(state, session_id):
    """Reconcile a saved execution with this specimen before imaging or accepting a stop."""
    meta = state.run_metadata
    action = meta.get("manipulation_result") or {}
    record = meta.get("mtc_execution") or {}
    task = binding(state.current_experiment_spec) or {}
    research = action.get("research") or {}
    proof = action.get("utm_placement") or {}
    receipt = record.get("receipt") or {}
    run_id = record.get("robot_run_id")
    specimen = (meta.get("specimen_result") or {}).get("specimen_id") or state.current_experiment_spec.get("specimen_id")
    if state.current_experiment_spec.get("fabrication_route"):
        from experiments.transfer_mass import job_id
        pickup = receipt.get("pickup_execution") or {}
        job = job_id(meta.get("specimen_result") or {})
        if (not job or research.get("print_job_id") != job or pickup.get("robot_run_id") != run_id
                or any(not pickup.get(k) or receipt.get("node_states", {}).get(pickup[k]) != "SUCCESS"
                       for k in ("node_id", "observation_node_id"))
                or pickup.get("station") != state.current_experiment_spec["fabrication_route"].get("station")):
            return {}
    if not (session_id and session_id == action.get("session_id") and run_id and specimen
            and action.get("ok") is True and action.get("workflow") == "saved_mtc"
            and action.get("status") == record.get("status") == receipt.get("status") == "SUCCEEDED"
            and action.get("plan_only") is False and receipt.get("plan_only") is False
            and proof and proof == receipt.get("utm_placement")
            and action.get("robot_run_id") == proof.get("robot_run_id") == receipt.get("robot_run_id") == run_id
            and task and task == action.get("mtc_task") == record.get("mtc_task")
            and all(receipt.get(k) == task.get(k) for k in ("task_id", "revision", "mode"))
            and research == record.get("research")
            and receipt.get("research") == {**research, "target": task.get("target")}
            and research.get("run_id") == state.run_id and research.get("experiment_id") == state.experiment_id
            and research.get("loop_id") == f"loop-{state.loop_count}" and research.get("specimen_id") == specimen
            and task.get("mode") == "planning"
            and ((state.mode == Mode.LIVE and task.get("target") == "physical" and record.get("confirm_live_execute") is True)
                 or (state.mode == Mode.TEST and task.get("target") == "isaac"))):
        return {}
    return {**proof, "session_id": session_id, "ready_for_utm_snapshot": True}


def report(response, packet, payload):
    """Saved task reports contain observed events only, never placeholder motion or quality metrics."""
    return {"schema": "manipulation_agent_report.v1", "status": response.get("status", "unavailable"),
            "execution_brief": {"run_id": packet["run_id"], "robot_run_id": response.get("robot_run_id"),
                                "task": payload["task_id"], "target_object": packet.get("specimen_id"),
                                "executor": "saved_mtc", "start_time": response.get("started_at"),
                                "end_time": response.get("finished_at")},
            "mtc_task": payload["mtc_task"], "measurements": response.get("measurements", {}),
            "pickup_execution": response.get("pickup_execution", {}),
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
        if state.mode != Mode.LIVE or (payload.get("dry_run") is not True and not payload["confirm_live_execute"]):
            return ["confirmed_live_execution_required"]
        from experiments.transfer_mass import WEIGH
        if task.task_id in WEIGH and not payload["dry_run"]:
            from agents.vision.pickup import matches
            if not matches(state, payload):
                return ["reviewed_pickup_observation_required"]
    elif state.mode != Mode.TEST or (task.target == "isaac" and task.mode != "planning"):
        return ["simulation_requires_test_mode_and_matching_target"]
    return []


_ACTIVE = {"STARTING", "RUNNING", "CANCELING", "PAUSED"}


def pending_run(state, payload, *, removal=False):
    """Only reattach to this exact task, specimen and experiment loop."""
    from .scene_attempt import active
    record = state.run_metadata.get("mtc_clear_execution" if removal else "mtc_execution") or {}
    if (payload["dry_run"] or not record.get("robot_run_id") or active(state) is not None
            or record.get("status") not in _ACTIVE | {"UNKNOWN"}
            or any(record.get(k) != payload[k] for k in ("mtc_task", "research", "runtime_mode", "dry_run", "confirm_live_execute"))):
        return None
    return record["robot_run_id"]


async def clear_fixture(agent, state, ctx, execution):
    from experiments.removal import AUTO_TASK, authorized, verified
    from utils.utm_clear_cycle import current_clear, TASK_ID
    from .decision import allows, claim_skill_execution, select_manipulation_tool
    continuing = execution.get("state") == "starting"
    execution.update(state="error", success=False, executor="saved_mtc", failure_code="RS_CLEARANCE_TASK_REQUIRED")
    if agent is None or not authorized(state):
        return
    task = state.current_experiment_spec["removal"]
    payload = payload_for(state, task, state.run_metadata["specimen_result"], {})
    destination = "discard_bin" if task["task_id"] == AUTO_TASK else "table"
    payload.update(confirm_live_execute=True, session_id=execution["session_id"], task_instruction=TASK_ID,
                   source_location="utm_platen", target_location=destination)
    if payload["dry_run"] or blockers(state, payload):
        return
    resume = pending_run(state, payload, removal=True)
    if continuing and not resume:
        execution.update(state="error", failure_code="MTC_STATUS_REVIEW_REQUIRED")
        return
    if not resume:
        execution.update(state="deciding")
        decision = await select_manipulation_tool(state, ctx, "lerobot.manipulation.start", payload,
            task_context=dict(task_id=TASK_ID, source_location="utm_platen", target_location=destination))
        execution["manipulation_decision"] = decision
        if (not allows(decision) or current_clear(state) is not execution or execution["state"] != "deciding"
                or not authorized(state) or state.is_paused or not claim_skill_execution(state, TASK_ID, payload)):
            execution.update(state="error", failure_code="MANIPULATION_REVIEW_REQUIRED")
            return
        execution.update(state="starting")
    else:
        execution.update(state="starting")
    result = await execute(agent, state, ctx, payload, removal=True, resume=resume)
    execution.update(removal_evidence=result.get("utm_removal"))
    if not result.get("ok") or current_clear(state) is not execution or not verified(state, execution):
        # Keep the clearance recovery key and report the underlying MTC failure.
        execution.update(state="error", failure_code="RS_REMOVAL_EVIDENCE_REQUIRED")
        if not result.get("ok"):
            execution["task_failure"] = {k: result[k] for k in
                ("status", "robot_run_id", "failure_code", "first_failure", "error", "message",
                 "not_dispatched", "admission", "owner_state") if result.get(k)}
        return
    execution.pop("failure_code", None)
    execution.update(state="waiting", success=None)


async def _status(agent, ctx, request):
    """Route transient transport exceptions through the same bounded receipt poll."""
    try:
        reply = await agent._call_tool(ctx, "lerobot.manipulation.status", request)
    except (ConnectionError, TimeoutError) as exc:
        return dict(ok=False, status="UNKNOWN", retryable_status=True,
                    robot_run_id=request["robot_run_id"], error=type(exc).__name__)
    if reply.get("robot_run_id") not in (None, request["robot_run_id"]):
        return dict(ok=False, status="UNKNOWN", failure_code="MTC_STATUS_REVIEW_REQUIRED")
    return reply


async def execute(agent, state, ctx, payload, *, removal=False, resume=None):
    """Issue one start. Poll only the returned run. A lost acknowledgement never replays it."""
    from .decision import _stopped
    request = {k: payload[k] for k in ("mtc_task", "research", "runtime_mode", "confirm_live_execute", "dry_run")}
    if _stopped(state):
        return {"ok": False, "failure_code": "STOP_REQUESTED"}
    if payload["dry_run"]:
        raise ValueError("Preflight cannot start a saved task")
    key = "mtc_clear_execution" if removal else "mtc_execution"
    previous = state.run_metadata.get(key) or {}
    same_task = previous.get("research") == request["research"] and previous.get("mtc_task") == request["mtc_task"]
    run_id = previous.get("robot_run_id") if same_task else None
    if (same_task and not run_id) or (resume and resume != pending_run(state, payload, removal=removal)):
        return {"ok": False, "status": "UNKNOWN", "failure_code": "MTC_STATUS_REVIEW_REQUIRED"}
    from .scene_attempt import active
    review = active(state)
    if review is not None:
        if (removal != bool(review.get("platen_return_review"))
                or (removal and previous != review["prior_execution"])
                or review['status'] != 'claimed' or review['source'] != run_id
                or previous.get('status') != 'FAILED' or payload['session_id'] != review['retry_session']):
            return {"ok": False, "failure_code": "MTC_STATUS_REVIEW_REQUIRED"}
        run_id = None  # A reviewed attempt needs a new console receipt. Only transfers tare.
    if run_id:
        request["robot_run_id"] = run_id
    from experiments import transfer_mass
    weighing = not removal and transfer_mass.required(state) and bool(state.current_experiment_spec.get("cas_scale"))
    if weighing and not run_id:
        try:
            state.run_metadata["transfer_tare"] = await asyncio.to_thread(transfer_mass.capture, state, ctx)
        except Exception as exc:
            return {"ok": False, "failure_code": "CAS_TARE_REQUIRED", "message": str(exc)}
        if _stopped(state) or state.is_paused:
            return {"ok": False, "failure_code": "STOP_REQUESTED"}
        if blockers(state, payload):
            return {"ok": False, "failure_code": "RS_PICKUP_REVIEW_REQUIRED"}
    record = previous if run_id else {**request, "status": "UNKNOWN"}
    state.run_metadata[key] = record
    cancel_sent = bool(run_id and previous.get("status") == "CANCELING")
    try:
        action = "status" if run_id else "start"
        if run_id:
            result = await _status(agent, ctx, dict(request))
        elif review is None:
            result = await agent._call_tool(ctx, "lerobot.manipulation.start", dict(request))
        else:
            from device_bridges.lerobot.saved_runs import scene_scope
            review.update(status='submitted', prior_execution=previous)
            with scene_scope(review, request):
                result = await agent._call_tool(ctx, "lerobot.manipulation.start", dict(request))
        run_id = run_id or result.get("robot_run_id")
        if run_id:
            request["robot_run_id"] = record["robot_run_id"] = run_id
        # Keep the last known status across brief console outages. Retry GET only.
        from .terminal_receipt import LOST, uncertain
        gaps = 0
        while True:
            transient = (run_id and result.get("robot_run_id") == run_id and result.get("status") == "UNKNOWN"
                         and (result.get("retryable_status") is True or (
                             result.get("ok") and result.get("id") == run_id and result.get("error") == LOST
                             and not result.get("finished_at") and not (weighing and uncertain(result)))))
            if not transient or gaps >= 12 or state.is_paused:
                if gaps:
                    record["observation_recovery"] = dict(attempts=gaps,
                        status="recovered" if result.get("ok") and result.get("status") != "UNKNOWN" else "held")
                record.update(receipt=result, status=result.get("status", "UNKNOWN"))
                if not (result.get("ok") and run_id and result.get("status") in _ACTIVE):
                    break
                gaps = 0
            else:
                gaps += 1
                record["observation_recovery"] = dict(attempts=gaps, status="reconnecting")
            cancel_sent |= result.get("status") == "CANCELING"
            await asyncio.sleep(0.5)
            cancel = not cancel_sent and _stopped(state)
            cancel_sent |= cancel
            result = (await agent._call_tool(ctx, "lerobot.manipulation.cancel", request) if cancel
                      else await _status(agent, ctx, request))
        if not cancel_sent and weighing and run_id and result.get('status')=='UNKNOWN':
            result = await late_terminal(agent, state, ctx, request, result)
            record.update(receipt=result,status=result.get('status','UNKNOWN'))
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
    if success and weighing:
        try:
            await asyncio.to_thread(transfer_mass.capture, state, ctx, state.run_metadata["transfer_tare"])
        except Exception as exc:
            # Placement is not repeated after a weighing error. The press gate holds.
            record["mass_error"] = str(exc)
    return {**result, "ok": success, "robot_run_id": run_id, "mtc_task": request["mtc_task"],
            "research": request["research"], "strategy": "saved_mtc", "workflow": "saved_mtc",
            "tool": "lerobot.manipulation." + action, "session_id": payload["session_id"],
            "simulated": state.mode == Mode.TEST,
            "execution_evidence": {"required": True, "observed": success, "robot_run_id": run_id},
            **({} if success else {"failure_code": result.get("failure_code") or (
                "MTC_PLAN_ONLY" if result.get("plan_only") else "MTC_EXECUTION_INCOMPLETE")})}


def pending_placement_check(state, payload, response):
    """Describe a successful transfer awaiting Vision. This cannot authorize the UTM."""
    job = response.get("robot_run_id")
    evidence = response.get("execution_evidence")
    research = response.get("research")
    placement = response.get("utm_placement")
    nodes = response.get("node_states")
    item = payload.get("specimen")
    specimen = item.get("specimen_id") if isinstance(item, dict) else None
    return bool(
        response.get("workflow") == response.get("strategy") == "saved_mtc"
        and response.get("ok") is True and response.get("status") == "SUCCEEDED"
        and response.get("simulated") is False and response.get("plan_only") is False
        and not (response.get("failure_code") or response.get("error") or response.get("warnings"))
        and isinstance(job, str) and job and job == response.get("id")
        and isinstance(evidence, dict) and evidence.get("observed") is True and evidence.get("robot_run_id") == job
        and isinstance(placement, dict) and placement.get("robot_run_id") == job
        and placement.get("source") == "mtc_terminal_utm_transfer"
        and isinstance(placement.get("node_id"), str) and placement["node_id"]
        and isinstance(nodes, dict) and placement["node_id"] in nodes
        and all(status == "SUCCESS" for status in nodes.values())
        and isinstance(research, dict) and isinstance(specimen, str) and specimen and research.get("specimen_id") == specimen
        and research.get("run_id") == state.run_id and research.get("experiment_id") == state.experiment_id
        and research.get("loop_id") == f"loop-{state.loop_count}"
    )


async def late_terminal(agent, state, ctx, request, result):
    """A native call may finish after the console reports a heartbeat gap."""
    from .decision import _stopped
    from .terminal_receipt import uncertain, matches
    if not uncertain(result) or request.get('robot_run_id') != result.get('id'):
        return result
    for _ in range(12):
        if _stopped(state) or state.is_paused:
            break
        await asyncio.sleep(0.5)
        if _stopped(state) or state.is_paused:
            break
        newer = await agent._call_tool(ctx, 'lerobot.manipulation.status', dict(request))
        if matches(result,newer):
            return newer
        if newer.get('robot_run_id') != result['id'] or not uncertain(newer):
            break
    return result
