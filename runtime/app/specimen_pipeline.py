"""One graph owner; only independent printer status reads run concurrently."""
import asyncio
from copy import copy, deepcopy

from experiments.specimen_queue import MONITORED, PrinterMonitorInterrupted, Queue
from experiments.transfer_mass import job_id
from orchestrator.state import Mode, Stage
from app.workcell_review import refresh_removal


def check(owner, state):
    if (owner._state is not state or state.mode != Mode.LIVE or state.is_paused
            or state.emergency_stop_requested or state.stop_requested or state.safe_stop_requested
            or owner._active_safety_sources()):
        raise RuntimeError("Queue held by workflow controls")


def pin(spec, route):
    spec = deepcopy(spec)
    spec.update(printer_profile_id=route["printer"], active_cam_camera_key=route["camera"],
                fabrication_route=route, mtc_task=route["task"])
    spec["workcell_transfer_review"]["task"] = route["task"]
    return spec


def project(state, plan, rows):
    state.run_metadata["specimen_pipeline"] = {
        "limit": plan["limit"], "width": plan["width"],
        "completed": sum(r["status"] == "accepted" for r in rows),
        "items": [dict(ordinal=r["n"], specimen_id=r["spec"]["specimen_id"], status=r["status"],
                       printer=r["route"]["printer"], station=r["route"]["station"], parameters=r["design"])
                  for r in rows]}


async def observe(owner, queue, entry):
    # Completion logic is shared with the serial path, but all job-specific
    # lookups and timeout writes must land on the captured job, never the foreground.
    watcher = copy(owner)
    packet, spec = entry["packet"], entry["spec"]
    watcher._state = owner._state.model_copy(deep=True, update=dict(loop_count=entry["n"]-1,
        current_experiment_spec=spec, run_metadata={"specimen_result":packet}))
    if hasattr(owner, "_append_planning_message"):
        watcher._append_planning_message = owner._append_planning_message
    try:
        result = await watcher._await_specimen_printer_completion_before_vision(spec, packet)
    except PrinterMonitorInterrupted:
        queue.move(entry["n"], "monitor_interrupted")
        raise
    except Exception:
        queue.move(entry["n"], "reconciliation_required")
        raise
    if (result.get("status") != "complete" or result.get("task_id") != job_id(packet)
            or result.get("run_id") != watcher._state.run_id or result.get("loop_id") != entry["n"]-1
            or result.get("specimen_id") != spec["specimen_id"]):
        queue.move(entry["n"], "reconciliation_required")
        raise RuntimeError("Printer completion does not match the submitted specimen")
    queue.move(entry["n"], "ready", completion=result)


def validate_packet(state, spec, route, packet):
    assignment = packet.get("device_assignment") or {}
    action = assignment.get("action") or {}
    if (not job_id(packet) or (packet.get("print_result") or {}).get("published") is not True
            or assignment.get("printer_profile_id") != route["printer"]
            or assignment.get("station") != route["station"] or action.get("cycle") != state.loop_count
            or action.get("run_id") != state.run_id or action.get("specimen_id") != spec["specimen_id"]
            or packet.get("specimen_id") != spec["specimen_id"]):
        raise RuntimeError("Unknown dispatch outcome. Reconcile the print; do not restart it.")


def pre_dispatch_wait(packet, spec):
    """Only the fleet's explicit no-send receipt may re-enter publication."""
    tool = packet.get("tool_result") or {}
    request = (packet.get("input_request") or {}).get("type")
    return (packet.get("requires_operator_input") is True
            and packet.get("specimen_id") == spec["specimen_id"]
            and not any(job_id(p) or p.get("published") or p.get("will_publish")
                        or p.get("print_result") for p in (packet, tool))
            and ((request == "printer_assignment" and tool.get("status") == "waiting"
                  and tool.get("failure_code") == "PRINTER_ASSIGNMENT_UNAVAILABLE"
                  and tool.get("published") is False and tool.get("will_publish") is False)
                 or (request == "printer_connection_info" and tool.get("requires_connection_info") is True
                     and tool.get("published") is False)))


async def resume_queue(owner, guardian_hold, *, operator_retry=False):
    """Resume an inactive queue from its journal, never a generic SPC restart."""
    from app import workcell_review
    state = owner._state
    metadata = state.run_metadata
    boundary = (state.run_id, state.experiment_id, state.loop_count, state.stage)
    context = deepcopy(metadata.get("_planning_resume_context") or {})
    try:
        plan = workcell_review.run_inputs(owner).get("schedule")
        if not plan or context.get("kind") != "planning_cycle_series":
            raise ValueError("Review the workcell and original queue first.")
        rejection = await owner._plc_service_start_rejection()
        if rejection:
            return rejection
        if getattr(owner, "_recovered_workcell", None):
            await workcell_review.verify_restored(owner)
        task = getattr(owner, "_run_task", None)
        if (owner._state is not state or state.mode != Mode.LIVE
                or boundary != (state.run_id, state.experiment_id, state.loop_count, state.stage)
                or context != metadata.get("_planning_resume_context")
                or workcell_review.run_inputs(owner).get("schedule") != plan
                or owner._planning_handoff_active() or (task and not task.done())
                or owner._active_safety_sources() or state.stop_requested or state.safe_stop_requested
                or state.emergency_stop_requested):
            raise ValueError("Queue or safety state changed during resume.")
        hold = guardian_hold(owner)
        if hold:
            raise ValueError(hold)
        queue = Queue(owner._paths.memory_root, state, plan)
        with queue.transaction() as db:
            rows = queue.rows(db)
            preflight = queue.awaiting_printer(db, rows, context)
        pending = [r for r in rows if r["status"] != "accepted"]
        resumable = MONITORED | {"ready", "waiting_approval", "waiting_input"}
        if (not pending and not preflight) or any(r["status"] not in resumable for r in pending):
            raise ValueError("Reconcile interrupted physical steps first.")
        spec = context["current_spec"]
        if (not preflight and not any(row["n"] == context["cycle_index"] and row["spec"]["specimen_id"] == spec["specimen_id"]
                    for row in rows) or context.get("total_cycles") != plan["limit"]):
            raise ValueError("Resume context does not match the queue.")
        prompt = next((r for r in pending if r["status"] == "waiting_input"), None)
        retry = prompt is not None
        if operator_retry and not retry:
            raise ValueError("No matching printer input.")
        request = metadata.get("pending_specimen_input") or {}
        if retry and (request.get("type") not in ("printer_assignment", "printer_connection_info")
                      or request["type"] != prompt.get("input_type")
                      or request.get("specimen_id") != prompt["spec"]["specimen_id"]
                      or context["cycle_index"] != prompt["n"]):
            raise ValueError("Resolve the pending printer input first.")
    except (KeyError, ValueError, RuntimeError) as exc:
        return dict(ok=False, status="blocked", message=str(exc))

    async def resume():
        try:
            return await run(owner, plan, spec, context["design_constraints"], retry_input=retry)
        except Exception as exc:
            if owner._state is state:
                state.is_paused = True
                await owner._emit_control_event("queue_held", "Check the queue before resuming.",
                                                {"error": type(exc).__name__})
            raise

    state.is_paused = False
    owner._set_planning_handoff_task(asyncio.create_task(resume()))
    return dict(ok=True, status="resumed", run_id=state.run_id)


async def run(owner, plan, first, constraints, *, retry_input=False):
    state = owner._state
    check(owner, state)
    queue = Queue(owner._paths.memory_root, state, plan)
    static = owner._closed_loop_static_design_constraints(constraints)
    watchers = {}
    spec = first
    metadata = state.run_metadata

    def guard():
        check(owner, state)
        for key, watcher in list(watchers.items()):
            if watcher.done():
                del watchers[key]
                watcher.result()

    def context(phase, n):
        owner._store_planning_resume_context(goal=state.active_goal, current_spec=spec,
            design_constraints=static, cycle_index=n, total_cycles=plan["limit"], phase=phase)

    try:
        while True:
            guard()
            rows = queue.rows()
            project(state, plan, rows)
            count = metadata["specimen_pipeline"]["completed"]
            if count == plan["limit"]:
                state.loop_count = count
                return dict(ok=True, decision="complete", message="All reviewed specimens completed.")
            pending = [r for r in rows if r["status"] != "accepted"]
            waiting = next((r for r in pending if r["status"] == "waiting_approval"), None)
            prompt = next((r for r in pending if r["status"] == "waiting_input"), None)
            if retry_input and not prompt:
                raise RuntimeError("No pending printer input")
            for r in pending:
                if r is prompt:
                    continue
                if r is waiting:
                    identity = r["spec"]["specimen_id"]
                    if (state.loop_count != r["n"]-1 or state.stage.value != r["resume_stage"]
                            or first.get("specimen_id") != identity
                            or state.current_experiment_spec.get("specimen_id") != identity
                            or job_id(metadata.get("specimen_result") or {}) != job_id(r["packet"])):
                        raise RuntimeError("Approval does not match the suspended specimen and stage")
                    continue
                if r["status"] not in MONITORED and r["status"] != "ready":
                    raise RuntimeError("Reconcile the interrupted physical step before continuing")
                if r["status"] in MONITORED and r["n"] not in watchers:
                    watchers[r["n"]] = asyncio.create_task(observe(owner, queue, r))
            if any(r["status"] == "monitor_interrupted" for r in pending):
                interrupted = [watchers[r["n"]] for r in pending if r["status"] == "monitor_interrupted"]
                await asyncio.wait(interrupted, timeout=.5, return_when=asyncio.FIRST_COMPLETED)
                continue
            lanes = [route for route in plan["routes"] if not any(
                r["route"]["station"] == route["station"] or r["route"]["printer"] == route["printer"]
                for r in pending)]
            route = None
            if prompt:
                if not retry_input:
                    return dict(ok=True, decision="pending_operator_input", message="Waiting for printer input.")
                n, spec, route = prompt["n"], prompt["spec"], prompt["route"]
                if (state.loop_count != n-1 or first.get("specimen_id") != spec["specimen_id"]
                        or state.current_experiment_spec.get("specimen_id") != spec["specimen_id"]
                        or first.get("fabrication_route") != route):
                    raise RuntimeError("Printer input does not match the suspended specimen")
                state.current_experiment_spec = spec
                refresh_removal(owner)
                spec = state.current_experiment_spec
                guard()
                queue.move(n, "sending")
                metadata.pop("pending_specimen_input", None)
                retry_input = False
            elif not waiting and len(pending) < plan["width"] and len(rows) < plan["limit"]:
                n = len(rows)+1
                for candidate in lanes:
                    if await asyncio.to_thread(owner._route_available, first, candidate):
                        route = candidate
                        break
                if route:
                    guard()
                    state.loop_count = n-1
                    if rows:
                        # A draft is not yet a journal entry. Keep the previous
                        # checkpoint if another printer loses status during design.
                        spec = await owner._run_planning_design_stage(previous_spec=spec, design_constraints=static,
                            cycle_index=n, total_cycles=plan["limit"], emit_handoff=True)
                    guard()
                    spec = pin(spec, route)
                    state.current_experiment_spec = spec
                    from agents.bo.agent import BOAgent
                    design = {k: spec[k] for k in BOAgent.DEFAULT_PARAMETER_SPACE if k in spec}
                    contract = metadata.get("orchestrator_design_contract") or {}
                    optimized = (contract.get("phase") != "fixed_replicate" and (
                        str(contract.get("source", "")).startswith("bo_agent_")
                        or "bo_setup_binding" in (metadata.get("orchestrator_planning_boundary") or {})))
                    queue.reserve(spec, route, design, optimized=optimized)
                    context("specimen", n)
                elif not pending:
                    guard()
                    context("printer_preflight", n)
                    queue.wait_for_printer(n, metadata["_planning_resume_context"])
                    state.is_paused = True
                    message = "No available printer. Check the reviewed printers and resume."
                    metadata["specimen_pipeline"]["hold"] = message
                    return dict(ok=True, decision="waiting_printer", message=message)
            if route:
                project(state, plan, queue.rows())
                guard()
                result = await owner._run_planning_specimen_stage(spec, defer_wait=True)
                packet = result["specimen"]
                if result.get("pending"):
                    if not pre_dispatch_wait(packet, spec):
                        raise RuntimeError("Unknown dispatch outcome. Reconcile the print before retrying.")
                    queue.move(n, "waiting_input", input_type=packet["input_request"]["type"])
                    return dict(ok=True, decision="pending_operator_input", message="Waiting for printer input.")
                validate_packet(state, spec, route, packet)
                snapshot = {k: metadata[k] for k in ("orchestrator_design_contract", "design_report",
                    "design_agent", "specimen_fabricated", "fabrication_report", "specimen_fabrication_report")
                    if k in metadata}
                queue.move(n, "printing", packet=packet, snapshot=snapshot)
                continue
            guard()
            ready = [r for r in pending if r["status"] == "ready"]
            if not ready and not waiting:
                await asyncio.wait(watchers.values(), timeout=.5, return_when=asyncio.FIRST_COMPLETED)
                continue
            item = waiting or min(ready, key=lambda r: r["changed"])
            n, spec = item["n"], item["spec"]
            resume = {}
            if waiting:
                spec = state.current_experiment_spec
                resume["resume_stage"] = Stage(item["resume_stage"])
            else:
                state.loop_count = n-1
                state.current_experiment_spec = spec
                if hasattr(owner, "_clear_previous_specimen_tail_state"):
                    owner._clear_previous_specimen_tail_state(spec["specimen_id"])
                metadata.pop("fixture_release", None)
                metadata.update(item["snapshot"], specimen_result=item["packet"])
                context("tail", n)
            refresh_removal(owner)
            spec = state.current_experiment_spec
            if not waiting:
                await owner._finish_planning_specimen(spec, item["packet"], item["completion"])
            guard()
            # Publishing the report above is repeatable. Only claim a physical
            # test once all concurrent observers have been checked.
            queue.move(n, "testing", resume=bool(waiting))
            project(state, plan, queue.rows())
            tail = await owner._run_planning_loop_tail(spec, cycle_index=count+1, total_cycles=plan["limit"], **resume)
            if (tail.get("ok") and state.is_paused
                    and tail.get("decision") in ("pending_operator_approval", "pending_guardian_review")):
                queue.move(n, "waiting_approval", resume_stage=state.stage.value)
                context("tail", n)
                return tail
            if not tail.get("ok") or (tail.get("decision") != "continue" and not tail.get("planned_final_stop")):
                project(state, plan, queue.rows())
                metadata["specimen_pipeline"]["hold"] = "Stopped · verify current specimen before resuming"
                return tail
            check(owner, state)
            proof = metadata.get("fixture_release") or metadata.get("workcell") or {}
            if (proof.get("released") is not True or proof.get("run_id") != state.run_id
                    or proof.get("specimen_id") != spec["specimen_id"] or proof.get("loop_id") != n-1):
                raise RuntimeError("Fresh verified fixture release required")
            queue.move(n, "accepted")
            if state.retry_counters:
                metadata.setdefault("completed_cycle_retries", {})[str(count+1)] = dict(state.retry_counters)
                state.retry_counters.clear()
    except PrinterMonitorInterrupted:
        state.is_paused = True
        project(state, plan, queue.rows())
        metadata["specimen_pipeline"]["hold"] = "Restore printer status and resume monitoring the original job."
        raise
    except (RuntimeError, ValueError, TimeoutError, asyncio.CancelledError):
        project(state, plan, queue.rows())
        metadata["specimen_pipeline"]["hold"] = "Review queue before resuming"
        raise
    finally:
        for watcher in watchers.values():
            watcher.cancel()
        await asyncio.gather(*watchers.values(), return_exceptions=True)
        if not metadata.get("specimen_pipeline", {}).get("hold"):
            project(state, plan, queue.rows())
