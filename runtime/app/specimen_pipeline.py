"""One shared test owner with independent printer and Design lanes."""
import asyncio
from copy import copy, deepcopy

from experiments.specimen_queue import MONITORED, PrinterMonitorInterrupted, Queue, has_lookahead, independent_slot
from policies.guardian_usage import printed_job
from experiments.transfer_mass import job_id
from experiments.equipment_scheduler import free_routes
from orchestrator.state import Mode, Stage
from app.workcell_review import refresh_removal
from app.workcell_lanes import next_release, settings_for
from orchestrator.workcell_scheduler import WorkcellCoordinator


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
    """Expose reservation order separately from the order of accepted results."""
    tested = sorted((r for r in rows if r["status"] == "accepted"), key=lambda r: r["changed"])
    order = {r["n"]: r.get("accepted_order", i) for i, r in enumerate(tested, 1)}
    state.run_metadata["specimen_pipeline"] = {
        "limit": plan["limit"], "width": plan["width"],
        "completed": len(tested), "remaining": plan["limit"] - len(tested),
        "unassigned": plan["limit"] - len(rows),
        "items": [dict(ordinal=r["n"], specimen_id=r["spec"]["specimen_id"], status=r["status"],
                       accepted_order=order.get(r["n"]), geometry_type=r["spec"].get("geometry_type"),
                       print_job_id=job_id(r.get("packet") or {}),
                       print_dispatched=bool(printed_job(r.get("packet"))),
                       **({"finish_after_gap": True} if (r.get("completion") or {}).get("finish_after_gap") else {}),
                       printer=r["route"]["printer"], station=r["route"]["station"], parameters=r["design"],
                       **r.get("timing", {}),
                       **({"catalog_observation": deepcopy(r["catalog_observation"])}
                          if r["status"] == "accepted" and r.get("catalog_observation") else {}))
                  for r in rows]}


async def _wait_for_monitor(owner, state, tasks, *, retry_after=None):
    """Wake on a printer event. Control ticks need no SQLite read or device probe."""
    loop = asyncio.get_running_loop()
    deadline = None if retry_after is None else loop.time() + retry_after
    while True:
        check(owner, state)
        remaining = None if deadline is None else deadline - loop.time()
        if remaining is not None and remaining <= 0:
            return
        done, _ = await asyncio.wait(tasks, timeout=.5 if remaining is None else min(.5, remaining),
                                     return_when=asyncio.FIRST_COMPLETED)
        if done:
            return


async def _probe_routes(owner, first, lanes, slots):
    """Probe independent devices together. Selection and errors follow review order."""
    while lanes and slots > 0:
        batch = []
        for lane in lanes[:slots]:
            if any(lane["printer"] == r["printer"] or lane["station"] == r["station"] for r in batch):
                break
            batch.append(lane)
        lanes = lanes[len(batch):]
        reads = asyncio.gather(*(asyncio.to_thread(owner._route_available, deepcopy(first), deepcopy(lane))
                                 for lane in batch), return_exceptions=True)
        # A cancelled to_thread still runs. Drain these reads before leaving the queue.
        try:
            results = await asyncio.shield(reads)
        except asyncio.CancelledError:
            await reads
            raise
        for lane, available in zip(batch, results, strict=True):
            if isinstance(available, (ConnectionError, TimeoutError)):
                # Only an availability read. No dispatch has been attempted.
                available = False
            if isinstance(available, BaseException):
                raise available
            yield lane, available


async def observe(owner, queue, entry, adaptive=None):
    # Completion logic is shared with the serial path, but all job-specific
    # lookups and timeout writes must land on the captured job, never the foreground.
    watcher = copy(owner)
    watcher._printer_watch_owner = owner
    watcher._restored_observation = bool(entry.get("status") == "monitor_interrupted"
                                         or getattr(owner, "_recovered_workcell", None))
    packet, spec = entry["packet"], entry["spec"]
    watcher._state = owner._state.model_copy(deep=True, update=dict(loop_count=entry["n"]-1,
        current_experiment_spec=spec, run_metadata={"specimen_result":packet}))
    if adaptive:
        watcher._workcell_progress = lambda data: adaptive.progress(entry["n"], data)
        if getattr(adaptive, "on_failure", None):
            watcher._workcell_failure = lambda data: adaptive.on_failure(entry, data)
    if hasattr(owner, "_append_planning_message"):
        watcher._append_planning_message = owner._append_planning_message
    try:
        try:
            result = await watcher._await_specimen_printer_completion_before_vision(spec, packet)
        except PrinterMonitorInterrupted:
            recovery = watcher._state.run_metadata.get("printer_wait_recovery") or {}
            from policies.guardian_condition import can_reobserve_print
            if not adaptive or not can_reobserve_print(owner._state, recovery, entry):
                raise
            check(owner, adaptive.state)
            adaptive.reobserve(entry)
            watcher._restored_observation = True
            watcher._state.is_paused = False
            watcher._state.run_metadata.pop("printer_wait_recovery", None)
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
    """Persist the exact admitted print, including SPC's verified files and manufacturing checks."""
    from device_bridges.printer_fleet.dispatch import digest

    prepared = state.current_experiment_spec
    locked = ("specimen_id", "candidate_id", "fabrication_route", "printer_profile_id",
              "specimen_size_mm", "geometry_type", "geometry_request", "campaign_receipt_sha256",
              "mtc_task", "experiment_devices", "cas_scale", "qm100t_trial", "removal")
    assignment = packet.get("device_assignment") or {}
    action = assignment.get("action") or {}
    if (not job_id(packet) or (packet.get("print_result") or {}).get("published") is not True
            or not prepared or prepared.get("fabrication_route") != route
            or any(prepared.get(k) != spec.get(k) for k in locked)
            or action.get("digest") != digest(prepared)
            or (action.get("stage"), action.get("operation"), action.get("attempt")) != ("spc", "print", 1)
            or assignment.get("printer_profile_id") != route["printer"]
            or assignment.get("station") != route["station"] or action.get("cycle") != state.loop_count
            or action.get("run_id") != state.run_id or action.get("specimen_id") != spec["specimen_id"]
            or packet.get("specimen_id") != spec["specimen_id"]):
        raise RuntimeError("Unknown dispatch outcome. Reconcile the print; do not restart it.")
    return deepcopy(prepared)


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
        restoring = bool(getattr(owner, "_recovered_workcell", None))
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
        if any(r["status"] == "waiting_approval" for r in pending):
            prompt = None  # A foreground review must finish before the printer question.
        retry = prompt is not None
        if operator_retry and not retry:
            raise ValueError("No matching printer input.")
        request = metadata.get("pending_specimen_input") or {}
        if retry and (request.get("type") not in ("printer_assignment", "printer_connection_info")
                      or request["type"] != prompt.get("input_type")
                      or request.get("specimen_id") != prompt["spec"]["specimen_id"]
                      or context["cycle_index"] != prompt["n"]):
            raise ValueError("Resolve the pending printer input first.")
        from app.rs_startup import resume_services
        def still_held():
            running = getattr(owner, "_run_task", None)
            return (owner._state is state and not owner._planning_handoff_active()
                    and (running is None or running.done())
                    and boundary == (state.run_id, state.experiment_id, state.loop_count, state.stage)
                    and context == metadata.get("_planning_resume_context")
                    and not guardian_hold(owner))
        await resume_services(owner, current=still_held)
        if restoring:
            await workcell_review.verify_restored(owner)
        if not still_held() or owner._active_safety_sources() or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested:
            raise ValueError("Queue changed during resume.")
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


def _reserve(queue, worker, spec, route, *, refill_of=None):
    state, plan = worker._state, queue.plan
    metadata = state.run_metadata
    from experiments.workcell_model import coordinates
    contract = metadata.get("orchestrator_design_contract") or {}
    design = coordinates(spec, contract)
    optimized = (contract.get("phase") != "fixed_replicate" and (
        str(contract.get("source", "")).startswith("bo_agent_")
        or "bo_setup_binding" in (metadata.get("orchestrator_planning_boundary") or {})))
    from agents.bo.catalog_search import adaptive, validate
    if adaptive(contract):
        point = validate(state, contract, spec)
        agreed = plan.get("catalog_search") or {}
        if (contract["catalog_domain"] != agreed.get("domain")
                or contract["optimization"]["initial_design_size"]
                != min(plan["limit"], agreed.get("initial_design_size", 0))):
            raise ValueError("Search controls do not match the reviewed workcell plan")
        design = {point["variable"]: point["value"]}
        optimized = True
    elif plan.get("catalog_search"):
        raise ValueError("Missing approved search contract for the next specimen")
    queue.reserve(spec, route, design, optimized=optimized, refill_of=refill_of,
                  camera_request=getattr(worker, "_queued_camera", None))


def _snapshot(meta):
    return {k: meta[k] for k in ("orchestrator_design_contract", "design_report", "design_agent",
            "specimen_fabricated", "fabrication_report", "specimen_fabrication_report")
            if k in meta}


async def run(owner, plan, first, constraints, *, retry_input=False):
    from app import device_recovery
    state = owner._state
    check(owner, state)
    queue = Queue(owner._paths.memory_root, state, plan)
    static = owner._closed_loop_static_design_constraints(constraints)
    watchers = {}
    probe_delay = .5
    spec = first
    metadata = state.run_metadata

    settings = settings_for(owner)
    enabled = settings.get("policy") == "coordinated" and plan["limit"] > 1
    coordinator = WorkcellCoordinator(state, plan["routes"], settings if enabled else None,
                                      memory_root=owner._paths.memory_root)
    await coordinator.start(first, plan["limit"])
    adaptive = coordinator.adaptive
    agents, equipment = coordinator.agents, coordinator.equipment

    def show(rows=None):
        rows = rows if rows is not None else queue.rows()
        project(state, plan, rows)
        coordinator.update(metadata["specimen_pipeline"], rows)

    def guard():
        check(owner, state)
        previous = len(watchers)
        for key, watcher in list(watchers.items()):
            if watcher.done():
                del watchers[key]
                watcher.result()
        return len(watchers) != previous

    def context(phase, n):
        owner._store_planning_resume_context(goal=state.active_goal, current_spec=spec,
            design_constraints=static, cycle_index=n, total_cycles=plan["limit"], phase=phase)

    async def design(worker, previous, ordinal):
        worker._state.loop_count = ordinal - 1
        with agents.stage("design", ordinal, background=worker is not owner):
            return await worker._run_planning_design_stage(previous_spec=previous, design_constraints=static,
                cycle_index=ordinal, total_cycles=plan["limit"], emit_handoff=True)

    async def send(worker, ordinal, prepared):
        target = worker._state
        target.current_experiment_spec = prepared
        guard()
        with agents.stage("fabrication", ordinal, background=worker is not owner):
            result = await worker._run_planning_specimen_stage(prepared, defer_wait=True)
        packet = result["specimen"]
        snapshot = _snapshot(target.run_metadata)
        if result.get("pending"):
            if not pre_dispatch_wait(packet, prepared):
                raise RuntimeError("Unknown dispatch outcome. Reconcile the print before retrying.")
            queue.move(ordinal, "waiting_input", input_type=packet["input_request"]["type"],
                       request=target.run_metadata.get("pending_specimen_input") or dict(
                           type=packet["input_request"]["type"], specimen_id=prepared["specimen_id"],
                           input_request=packet["input_request"]),
                       snapshot=snapshot)
            return False
        reserved = queue.rows()[ordinal-1]
        published = validate_packet(target, reserved["spec"], reserved["route"], packet)
        queue.move(ordinal, "printing", spec=published, packet=packet, snapshot=snapshot)
        return True

    async def refill(peer, previous):
        # No speculative publication. A live measure ticket is minted only
        # after confirm_transfer has verified the physical placement and mass.
        guard()
        ticket = release.ticket
        ordinal = release.ordinal
        lane = item["route"]
        if not queue.handoff(ticket, lane, ordinal):
            return "Placement not confirmed"
        equipment.placed(item["n"])
        show()
        async for _, available in _probe_routes(owner, first, [lane], 1):
            if adaptive:
                adaptive.availability(lane, available)
            if not available:
                return "Printer unavailable"
        guard()
        try:
            prepared = pin(await release.prepared_design(lambda: design(peer, previous, ordinal)), lane)
        except (ValueError, RuntimeError, OSError) as exc:
            # No reservation or printer effect yet. Retry on the main graph
            # after the current observation, including any operator review.
            guard()
            return f"Design deferred ({type(exc).__name__})"
        guard()
        coordinator.rank([lane], prepared, ordinal, pinned=True)
        _reserve(queue, peer, prepared, lane, refill_of=ticket["id"])
        show()
        try:
            published = await send(peer, ordinal, prepared)
        except BaseException:
            # An in-flight slice can outlive the graph task. Fence any late
            # publish and keep the unknown outcome for ordinary reconciliation.
            queue.interrupt_refill(ordinal, ticket["id"])
            raise
        show()
        if not published:
            return "Printer input required"
        entry = queue.rows()[ordinal-1]
        watchers[ordinal] = asyncio.create_task(observe(owner, queue, entry, adaptive))

    try:
        while True:
            guard()
            rows = queue.rows()
            show(rows)
            count = metadata["specimen_pipeline"]["completed"]
            if count == plan["limit"]:
                state.loop_count = count
                return dict(ok=True, decision="complete", message="All reviewed specimens completed.")
            pending = [r for r in rows if r["status"] != "accepted"]
            ready = [r for r in pending if r["status"] == "ready"]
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
                    watchers[r["n"]] = asyncio.create_task(observe(owner, queue, r, adaptive))
            if any(r["status"] == "monitor_interrupted" for r in pending):
                # Resume only observes the known jobs. Also surface a failure on
                # the other lane immediately, even if the restored job is slow.
                metadata["specimen_pipeline"]["waiting_for"] = "monitor_recovery"
                await _wait_for_monitor(owner, state, tuple(watchers.values()))
                continue
            lanes = free_routes(plan["routes"], pending)
            route = None
            retry_after = None
            if prompt and not waiting:
                if not retry_input:
                    if prompt.get("refill_of"):
                        # A pre-dispatch question belongs to this printer only.
                        # Restore it after the active test has committed.
                        spec = prompt["spec"]
                        state.current_experiment_spec = spec
                        state.loop_count = prompt["n"] - 1
                        state.stage = Stage.SPECIMEN
                        metadata.update(prompt["snapshot"], pending_specimen_input=prompt["request"])
                        context("specimen", prompt["n"])
                    state.is_paused = True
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
            elif (not waiting and len(pending) < plan["width"] and len(rows) < plan["limit"]
                  and (not pending or has_lookahead(state) or (
                      not ready and independent_slot(metadata.get("orchestrator_design_contract") or {}, len(rows))))):
                n = len(rows)+1
                proposed = metadata.get("next_design_request") or {}
                target = {**spec, **(proposed.get("constraints") or proposed.get("parameters") or {})} if rows else first
                lanes = coordinator.rank(lanes, target, n, pinned=not rows)
                slots = plan["width"] - len(pending)
                # Keep the other available replies in this same batch. A draft can differ
                # from the design used to pre-rank routes, especially at an LHS/BO boundary.
                available_lanes = []
                compare = rows and coordinator.operations and coordinator.operations.dynamic and slots > 1
                async for candidate, available in _probe_routes(owner, first, lanes, slots):
                    if adaptive:
                        adaptive.availability(candidate, available)
                    # A monitor may have committed a ready row during the probe.
                    # Re-read the journal before admitting or waiting on stale work.
                    if guard():
                        latest = queue.rows()
                        show(latest)
                        ready = [r for r in latest if r["status"] == "ready"]
                        if not has_lookahead(state):
                            break
                    if available:
                        available_lanes.append(candidate)
                        route = available_lanes[0]
                        if not compare or len(available_lanes) >= slots:
                            break
                if route:
                    state.loop_count = n-1
                    if rows:
                        # A draft is not yet a journal entry. Keep the previous
                        # checkpoint if another printer loses status during design.
                        spec = await design(owner, spec, n)
                        if compare and len(available_lanes) > 1:
                            route = coordinator.rank(available_lanes, spec, n)[0]
                    guard()
                    spec = pin(spec, route)
                    state.current_experiment_spec = spec
                    _reserve(queue, owner, spec, route)
                    context("specimen", n)
                elif not pending:
                    guard()
                    context("printer_preflight", n)
                    queue.wait_for_printer(n, metadata["_planning_resume_context"])
                    state.is_paused = True
                    message = "No available printer. Check the reviewed printers and resume."
                    metadata["specimen_pipeline"]["hold"] = message
                    return dict(ok=True, decision="waiting_printer", message=message)
                elif not ready:
                    # Recheck a busy spare lane with bounded backoff only while
                    # another print is running. Completion wakes us immediately.
                    retry_after = probe_delay
                    probe_delay = min(5., probe_delay * 2)
            if route:
                device_recovery.retire(owner)
                probe_delay = .5
                show()
                guard()
                if not await send(owner, n, spec):
                    state.is_paused = True
                    return dict(ok=True, decision="pending_operator_input", message="Waiting for printer input.")
                continue
            if not ready and not waiting:
                if not watchers:
                    raise RuntimeError("Reconcile queue with no active printer monitor")
                metadata["specimen_pipeline"]["waiting_for"] = (
                    "available_lane" if retry_after else "measurements"
                    if len(rows) < plan["limit"] and len(pending) < plan["width"] else "print_completion")
                # Let each newly created watcher append its start event before sealing the transcript.
                await asyncio.sleep(0)
                await device_recovery.arm(owner, pending=pending)
                await _wait_for_monitor(owner, state, tuple(watchers.values()), retry_after=retry_after)
                continue
            probe_delay = .5
            if not waiting:
                window = await coordinator.pickup_window(ready, watchers)
                if window:
                    peer, seconds = window
                    metadata["specimen_pipeline"]["waiting_for"] = "pickup_order"
                    await _wait_for_monitor(owner, state, (watchers[peer],), retry_after=seconds)
                    # Reread receipts even on timeout. Never dispatch from ETA alone.
                    continue
            device_recovery.retire(owner)
            item = waiting or await coordinator.pickup(ready)
            guard()
            n, spec = item["n"], item["spec"]
            resume = {}
            release = None
            if enabled and not waiting and plan["width"] == 2 and len(pending) == 2:
                release = next_release(owner, coordinator, item, refill, prepare=design)
                if release:
                    resume["printer_release"] = release
            equipment.begin(item)
            if item.get("handoff"):
                equipment.placed(n)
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
                if item.get("camera_request"):
                    from app.workcell_camera import prepare_queued
                    await prepare_queued(owner, item["camera_request"])
                    guard()
                await owner._finish_planning_specimen(spec, item["packet"], item["completion"])
            guard()
            # Publishing the report above is repeatable. Only claim a physical
            # test once all concurrent observers have been checked.
            queue.move(n, "testing", resume=bool(waiting))
            show()
            with agents.stage("shared_tail", n):
                tail = await owner._run_planning_loop_tail(spec, cycle_index=count+1, total_cycles=plan["limit"], **resume)
            if release:
                await release.settle()
            if (tail.get("ok") and state.is_paused
                    and tail.get("decision") in ("pending_operator_approval", "pending_guardian_review")):
                queue.move(n, "waiting_approval", resume_stage=state.stage.value)
                context("tail", n)
                return tail
            if not tail.get("ok") or (tail.get("decision") != "continue" and not tail.get("planned_final_stop")):
                show()
                metadata["specimen_pipeline"]["hold"] = "Stopped · verify current specimen before resuming"
                return tail
            check(owner, state)
            proof = metadata.get("fixture_release") or metadata.get("workcell") or {}
            if (proof.get("released") is not True or proof.get("run_id") != state.run_id
                    or proof.get("specimen_id") != spec["specimen_id"] or proof.get("loop_id") != n-1):
                raise RuntimeError("Fresh verified fixture release required")
            accepted = {}
            if (metadata.get("orchestrator_design_contract") or {}).get("phase") == "catalog_request":
                bo = metadata.get("bo_agent") or {}
                observation = bo.get("catalog_observation") or {}
                if bo.get("ok") is True and observation:
                    if (observation.get("specimen_id") != spec["specimen_id"]
                            or observation.get("ordinal") != n or observation.get("run_id") != state.run_id):
                        raise ValueError("Catalog observation belongs to another specimen")
                    accepted["catalog_observation"] = observation
            queue.move(n, "accepted", **accepted)
            equipment.finish()
            if state.retry_counters:
                metadata.setdefault("completed_cycle_retries", {})[str(count+1)] = dict(state.retry_counters)
                state.retry_counters.clear()
    except PrinterMonitorInterrupted:
        state.is_paused = True
        show()
        metadata["specimen_pipeline"]["hold"] = "Restore printer status and resume monitoring the original job."
        raise
    except (RuntimeError, ValueError, TimeoutError, asyncio.CancelledError):
        show()
        metadata["specimen_pipeline"]["hold"] = "Review queue before resuming"
        raise
    finally:
        device_recovery.retire(owner)
        await agents.close()
        for watcher in watchers.values():
            watcher.cancel()
        await asyncio.gather(*watchers.values(), return_exceptions=True)
        if not metadata.get("specimen_pipeline", {}).get("hold"):
            show()
        await coordinator.close()
