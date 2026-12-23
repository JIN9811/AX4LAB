"""Connect reviewed ORC handoffs to MAN at the scheduled workcell boundary."""
import asyncio
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic

from agents.manipulation.preparation import PlanningStartupRejected, ensure_ready
from app import workcell_review as wc
from app.specimen_pipeline import check
from device_bridges.lerobot import saved_runs
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode, Stage


class PreparationError(RuntimeError):
    pass


def removal_review(state, task, expected, observed):
    """Record what was validated, without issuing a removal approval."""
    from experiments.removal import matches_identity
    from utils.utm_clear_cycle import scope
    if (state.current_experiment_spec.get("removal") != task or not matches_identity(task, observed)
            or (expected is not None and (not matches_identity(task, expected) or expected != observed))):
        raise PreparationError("The reviewed removal task changed. Check the saved task and revision.")
    return dict(**scope(state), experiment_id=state.experiment_id, task=deepcopy(task), identity=deepcopy(observed))


def _review_matches(owner, inputs):
    review = getattr(owner, "_rs_service_review", None)
    boundary = owner._state.run_metadata.get("orchestrator_planning_boundary")
    return bool(review and boundary is not None and review[0] is boundary
                and review[1] == fingerprint(inputs))


async def resume_services(owner, *, current):
    """Restore missing services at a reviewed Resume boundary. Never dispatch a task."""
    if (owner._state.run_metadata.get("rs_preparation") or {}).get("after_park"):
        return  # The active handoff owns the complete live recheck, including the printer receipt.
    if not getattr(owner, "_rs_service_review", None):
        return
    from app import main
    state = owner._state
    inputs = wc.run_inputs(owner)
    task = inputs.get("mtc_task") or {}
    if not _review_matches(owner, inputs) or task.get("target") != "physical" or task.get("mode") != "planning":
        return
    scope = wc._scope(owner)
    spec = state.current_experiment_spec
    if (state.mode != Mode.LIVE or spec.get("dry_run") or owner._is_planning_test_spec(spec)
            or any((source.get("execution_policy") or {}).get("manipulation", "execute") != "execute"
                   for source in (state.run_metadata, spec))):
        return
    ctx = owner._execution_context_for_owner("manipulation_agent", Stage.MANIPULATION)

    def guard():
        if (owner._state is not state or not current() or wc._scope(owner) != scope
                or not _review_matches(owner, wc.run_inputs(owner)) or owner._active_safety_sources()
                or main.app.state.experiment_devices.snapshot()["revision"] != inputs["device_revision"]
                or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
            raise PreparationError("RS resume interrupted")

    guard()
    result = await asyncio.to_thread(ctx.tools.call, "lerobot.manipulation.services", {})
    guard()
    rows = result.get("services") or {}
    # A paused in-flight MTC job owns its execution. Its normal Resume path
    # must never start a second job or replace the running controller.
    console = (rows.get("tasks") or {}).get("status") or {}
    if console.get("active_run") or (console.get("backend") or {}).get("busy"):
        return
    from agents.manipulation.preparation import _inspect
    try:
        if rows and _inspect(rows) == "ready":
            return
    except RuntimeError:
        # ensure_ready handles a pending CAN link recovery with the same sample.
        pass
    previous = state.run_metadata.get("rs_preparation") or {}
    try:
        await ensure_ready(state, ctx, task, approved=True, guard=guard, resuming=True, initial=result)
        state.run_metadata["rs_preparation"]["phase"] = "ready"
    finally:
        if "removal_review" in previous:
            state.run_metadata["rs_preparation"]["removal_review"] = previous["removal_review"]


async def inspect_workcell(owner, inputs, devices, snap):
    view = dict(devices=inputs["experiment_devices"], issues=[])
    await wc._inspect(owner, view, devices, snap, True, bool(inputs.get("qm100t_trial")))
    return view


async def design_and_inspect(owner, design, **arguments):
    """Run the workcell inventory read beside Design. Only Design owns the graph."""
    from app import main
    state = owner._state
    boundary = state.run_metadata.get("orchestrator_planning_boundary") or {}
    inputs = wc.run_inputs(owner) if (state.mode == Mode.LIVE and boundary.get("workcell_review_required")) else {}
    plan = inputs.get("schedule") or {}
    routes = plan.get("routes") or []
    if not (inputs.get("mtc_task") and routes and routes[0].get("task") == inputs["mtc_task"]):
        return await design(**arguments), None
    devices = main.app.state.experiment_devices
    snap = devices.snapshot()
    scope = wc._scope(owner)
    progress = dict(run_id=state.run_id, task=deepcopy(inputs["mtc_task"]),
                    route=deepcopy(routes[0]), phase="checking", connected={}, started=[])
    state.run_metadata["rs_preparation"] = progress
    job = asyncio.create_task(inspect_workcell(owner, inputs, devices, snap), name="man.workcell_inventory")
    try:
        spec = await design(**arguments)
        try:
            view = await job
        except Exception:
            # The existing live review handles a transient read or surfaces a
            # persistent error at its normal resumable handoff.
            return spec, None
        if (owner._state is not state or scope != wc._scope(owner) or view.get("issues")
                or devices.snapshot()["revision"] != snap["revision"]
                or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
                or state.is_paused or inputs != wc.run_inputs(owner)):
            return spec, None
        return spec, view
    finally:
        if not job.done():
            job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        if state.run_metadata.get("rs_preparation") is progress:
            state.run_metadata.pop("rs_preparation", None)


async def verify_pickup_tasks(routes):
    """Check distinct scheduled MTC documents concurrently, retaining lane order."""
    checks = [saved_runs.Binding.model_validate(lane["task"]) for lane in routes]
    if len(checks) == 1:
        return await saved_runs._check_pickup_task(checks[0])
    jobs = [asyncio.create_task(saved_runs._check_pickup_task(task),
                                name="man.pickup." + task.task_id) for task in checks]
    try:
        await asyncio.gather(*jobs)
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


async def before_fabrication(owner, spec, *, initial_view=None, after_park=None):
    from app import main, rs_after_park
    state = owner._state
    inputs = wc.run_inputs(owner)
    if "mtc_task" not in inputs:
        if after_park:
            raise PreparationError("The reviewed transfer task is missing.")
        return
    permit, owner._rs_startup_permit = getattr(owner, "_rs_startup_permit", None), None
    scope = wc._scope(owner)
    devices = main.app.state.experiment_devices
    snap = devices.snapshot()
    scheduled = inputs["schedule"]
    trial = inputs.get("qm100t_trial")
    approved = (bool(permit and permit[0] == scope[2] and permit[2] == fingerprint(inputs))
                if permit else _review_matches(owner, inputs))
    route = spec.get("fabrication_route") or {}
    defer = after_park is None and rs_after_park.eligible(state, spec, inputs)
    completed = None

    def guard():
        check(owner, state)
        if after_park and (rs_after_park.identity(owner, inputs) != after_park
                           or state.stage != Stage.VISION or state.run_metadata.get("rs_preparation_restore")
                           or (completed is not None and completed != rs_after_park._cleared_scope(state))):
            raise PreparationError("The completed printer handoff changed.")
        for source in (spec, state.run_metadata):
            policy = source.get("execution_policy")
            if policy and (not isinstance(policy, dict) or policy.get("manipulation") != "execute"):
                raise PreparationError("The selected execution policy does not permit RS startup.")
        if owner._is_planning_test_spec(spec) or spec.get("dry_run", False) is not False:
            raise PreparationError("A test cannot authorize RS startup.")
        if (wc._scope(owner) != scope or wc.run_inputs(owner) != inputs
                or (permit and approved and monotonic() >= permit[1])
                or inputs.get("device_revision") != snap["revision"]
                or devices.snapshot()["revision"] != snap["revision"]
                or not snap["roles"]["robot"]["policy_matches"]
                or wc.selection(owner._paths.memory_root) != inputs["experiment_devices"]
                or wc.requirements(owner) != (True, bool(trial))
                or route not in scheduled["routes"] or route["task"] != spec.get("mtc_task")
                or spec.get("specimen_size_mm") != inputs["size"]
                or wc.scale_binding(owner) != inputs["cas_scale"]):
            raise PreparationError("The approved RS workcell changed. Review the run again.")

    expected = inputs.get("removal_identity")

    async def verify(*, live, initial=None):
        nonlocal expected, completed
        guard()
        if after_park:
            # The assigned terminal printer is intentionally still reserved. Its own
            # claim and the independent UTM reservation are checked on both sides.
            scope = rs_after_park.terminal(owner)
            if completed is not None and completed != scope:
                raise PreparationError("The assigned printer job changed.")
            completed = scope
            view = dict(devices=inputs["experiment_devices"], issues=[])
            await wc._inspect(owner, view, devices, snap, True, bool(trial), recovering=True)
            if scope != rs_after_park.terminal(owner):
                raise PreparationError("The assigned printer job changed.")
        else:
            view = initial if initial is not None else await inspect_workcell(owner, inputs, devices, snap)
        if (view["issues"] or (live and view.get("preparation_required"))
                or any(r not in view["routes"] for r in scheduled["routes"])
                or (scheduled.get("removal") and scheduled["removal"] != view.get("removal"))
                or (trial and trial["flow_digest"] != view.get("flow_digest"))):
            raise PreparationError("Check the live RS routes, task revisions, scale and test method.")
        guard()
        if scheduled.get("removal") and not view.get("preparation_required"):
            review = removal_review(state, scheduled["removal"], expected, view.get("removal_identity"))
            expected = review["identity"]
            return review
        return None

    step = "workcell review"
    try:
        # Reuse the inventory for the first review only. A cold service index
        # must be inspected again before startup. MAN always reads current
        # service state, and the dispatch review below always reads live tasks.
        if initial_view and initial_view.get("preparation_required"):
            initial_view = None
        checked = await verify(live=not approved, initial=None if defer else initial_view)
        step = "service readiness"
        ctx = owner._execution_context_for_owner("manipulation_agent", Stage.MANIPULATION)
        if defer:
            await rs_after_park.idle_for_printer(ctx)
            if checked:
                await verify_pickup_tasks(scheduled["routes"])
            guard()
            if state.run_metadata.get("rs_preparation_restore"):
                from app import rs_checkpoint
                rs_checkpoint.claim(owner, state)
                state.run_metadata.pop("rs_preparation_restore")
            owner._rs_startup_permit = permit
            state.run_metadata["rs_preparation"] = dict(run_id=state.run_id, task=deepcopy(route["task"]),
                    phase="awaiting_printer", started=[], after_park=rs_after_park.identity(owner, inputs))
            return
        await ensure_ready(state, ctx, route["task"], approved=approved, guard=guard)
        step = "live task review"
        checked = await verify(live=True)
        step = "pickup task verification"
        await verify_pickup_tasks(scheduled["routes"])
        guard()
        progress = state.run_metadata.setdefault("rs_preparation", {})
        if after_park and rs_after_park.terminal(owner) != completed:
            raise PreparationError("The assigned printer job changed.")
        if checked:
            progress["removal_review"] = checked
        if state.run_metadata.get("rs_preparation_restore"):
            from app import rs_checkpoint
            rs_checkpoint.claim(owner, state)
            state.run_metadata.pop("rs_preparation_restore")
        if after_park:
            progress.pop("after_park", None)
            progress.pop("failed_step", None)
        progress["phase"] = "ready"
    except Exception as exc:
        progress = state.run_metadata.setdefault("rs_preparation", {})
        progress.update(phase="blocked", run_id=state.run_id, failed_step=step)
        if isinstance(exc, PreparationError):
            raise
        if step == "service readiness" and isinstance(exc, PlanningStartupRejected):
            # The services snapshot predates this attempt. Do not describe it
            # as the current state after a partial planning startup.
            raise PreparationError(f"MAN {step} failed. {exc}.") from exc
        # Limit external diagnostics to known messages and fixed service names.
        known = {
            "RS is busy, inhibited or bound to another environment", "RS ownership is ambiguous",
            "RS status unavailable", "RS console does not support experiment bindings",
            "RS startup was not authorized", "RS preparation interrupted",
            "RS planning or scene did not become ready", "RS service changed during preparation",
            "MAN did not confirm current RS preparation",
        }
        missing = [key for key in ("controller", "planning", "workcell", "tasks", "vision")
                   if (progress.get("connected") or {}).get(key) is False]
        reason = str(exc) if str(exc) in known else "Readiness could not be verified"
        detail = f" Offline services: {', '.join(missing)}." if missing else ""
        raise PreparationError(f"MAN {step} failed. {reason}.{detail}") from exc


@dataclass(frozen=True)
class PreparationRetry:
    boundary: dict
    identity: str
    constraints: dict
    total_cycles: int


def _identity(owner):
    state = owner._state
    return fingerprint([wc._scope(owner), state.loop_count, state.current_experiment_spec,
                        state.run_metadata.get("planning_cycle_contract"),
                        state.run_metadata.get("orchestrator_planning_boundary"), wc.run_inputs(owner)])


def hold_preparation(owner, boundary, spec, constraints, total_cycles):
    """Only a failed pre-fabrication check can leave this one-process continuation."""
    state = owner._state
    if (state.stage != Stage.SPECIMEN or state.mode != Mode.LIVE or state.loop_count != 0
            or state.run_metadata.get("orchestrator_planning_boundary") is not boundary
            or not boundary.get("workcell_review_required") or spec != state.current_experiment_spec
            or (state.run_metadata.get("rs_preparation") or {}).get("phase") != "blocked"):
        return
    owner._pending_rs_fabrication = PreparationRetry(boundary, _identity(owner), deepcopy(constraints), total_cycles)
    state.is_paused = True


async def resume(owner):
    """Reinspect the same reviewed run. Each missing service gets a fresh start request."""
    from app.experiment_library import handoff_hold
    from app.resume_routing import _guardian_resume_hold
    state = owner._state
    retry = owner._pending_rs_fabrication

    def current(*, scheduled=False):
        task = getattr(owner, "_run_task", None)
        progress = state.run_metadata.get("rs_preparation") or {}
        try:
            return (owner._state is state and owner._pending_rs_fabrication is retry
                    and state.stage == Stage.SPECIMEN and state.is_paused and state.mode == Mode.LIVE
                    and progress.get("run_id") == state.run_id and progress.get("phase") == "blocked"
                    and state.run_metadata.get("orchestrator_planning_boundary") is retry.boundary
                    and (scheduled or not owner._planning_handoff_active()) and (not task or task.done())
                    and not owner._planning_request_lock.locked() and not owner._active_safety_sources()
                    and not (state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested)
                    and getattr(owner, "_rs_startup_permit", None) is None
                    and _identity(owner) == retry.identity)
        except (KeyError, TypeError, ValueError):
            return False

    blocked = dict(ok=False, status="blocked", message="RS preparation or the reviewed run changed.")
    async with owner._error_resume_lock:
        if not current():
            return blocked
        if rejection := await owner._plc_service_start_rejection():
            return rejection
        if not current():
            return blocked
        if reason := _guardian_resume_hold(owner):
            return dict(ok=False, status="blocked", message=reason)
        if hold := handoff_hold(owner):
            return hold
        async def proceed():
            # Control or device selection may change between scheduling and entry.
            if not current(scheduled=True) or _guardian_resume_hold(owner):
                return blocked
            owner._pending_rs_fabrication = None
            state.is_paused = False
            return await owner._run_admitted_series(retry.boundary, retry.total_cycles, None, rs_retry=retry)

        owner._set_planning_handoff_task(asyncio.create_task(proceed()))
        return dict(ok=True, status="resuming", run_id=state.run_id, resume_stage="rs_preparation", cycle_index=1)
