"""MAN's single, run-authorized service proposal. This never submits a robot task."""
import asyncio
import re
from time import monotonic

from agents.manipulation.decision import select_manipulation_tool
from device_bridges.lerobot.saved_runs import startup_scope
from experiments.device_selection import RS
from orchestrator.state import Mode


class PlanningStartupRejected(RuntimeError):
    """A terminal planning start reply. Never copy process output into the run."""
    code = "RS_PLANNING_STARTUP_REJECTED"

    def __init__(self, message):
        if message != "Motor feedback restored; powered joints have no verified HOLD handoff" and not (
                isinstance(message, str) and re.fullmatch(
                r"Existing motor fault retained: (left|right): Motor [1-7] on can[0-9]{1,10}: no fresh mode 2 status",
                message)):
            message = "Planning service startup rejected"
        super().__init__(message)


def _inspect(services):
    controller, planning, tasks, vision = (services[k] for k in ("controller", "planning", "tasks", "vision"))
    console = tasks.get("status") or {}
    backend = console.get("backend") or {}
    if controller.get("measured_start_pending") is True:
        # The registered reader owns feedback only. A reviewed planning start
        # is still required. This signal never conveys readiness for transfer.
        if (controller["connected"] is True and controller.get("enabled") is False
                and controller.get("state") == "disabled" and not controller.get("off_unconfirmed")
                and not controller.get("feedback_pending") and not controller.get("restore_owner_pid")
                and not console and not vision.get("busy") and not planning.get("container_running")
                and (planning.get("lifecycle") or {}).get("phase") in (None, "stopped", "startup_failed")
                and all(row.get("connected") is False for row in (planning, tasks, vision, services["workcell"]))):
            return "planning"
        raise RuntimeError("RS ownership is ambiguous")
    if (console.get("active_run") or backend.get("recovery_required") or backend.get("unresolved")
            or backend.get("busy") or vision.get("busy") or controller.get("interrupted")
            or (controller["connected"] and controller.get("enabled") is not True)
            or (tasks["connected"] and (backend.get("mode") != "planning"
                                       or backend.get("environment") != "physical"))):
        raise RuntimeError("RS is busy, inhibited or bound to another environment")
    if not controller["connected"]:
        phase = (planning.get("lifecycle") or {}).get("phase")
        if phase in ("starting", "starting_services") or controller.get("feedback_pending"):
            return "synchronizing"
        # The task console and MoveIt may outlive the joint feedback process.
        # The provider verifies the dead PID again under the planning lock.
        if controller.get("restore_owner_pid") and phase == "ready":
            return "planning"
        if (planning["connected"] or backend.get("connected") or vision["connected"]
                or controller.get("state") not in ("stale", "unavailable")
                or planning.get("state") not in ("stale", "unavailable")
                or phase == "stopping"):
            raise RuntimeError("RS ownership is ambiguous")
        return "planning"
    if planning.get("container_running") is False:
        return "planning"
    if not services["workcell"]["connected"]:
        return "workcell"
    if not (planning["connected"] and planning["state"] == "connected"
            and planning.get("revision_current")
            and planning.get("bed_revision_current")):
        return "synchronizing"
    if not tasks["connected"]:
        return "tasks"
    if backend.get("connected") and backend.get("research_binding") != 1:
        raise RuntimeError("RS console does not support experiment bindings")
    if not vision["connected"]:
        return "vision"
    if not (backend.get("connected") and backend.get("ready") and backend.get("plan_ready")):
        return "synchronizing"
    return "ready"


async def ensure_ready(state, ctx, task, *, approved, guard, resuming=False, initial=None):
    if state.mode != Mode.LIVE or task.get("target") != "physical" or task.get("mode") != "planning":
        raise RuntimeError("RS startup is limited to reviewed physical plans")
    progress = dict(run_id=state.run_id, phase="checking", started=[], task=dict(task))
    state.run_metadata["rs_preparation"] = progress

    paused = state.is_paused if resuming else False

    def check():
        guard()
        if (progress["phase"] == "blocked" or state.mode != Mode.LIVE or state.is_paused != paused or state.emergency_stop_requested
                or state.stop_requested or state.safe_stop_requested or state.run_id != progress["run_id"]):
            raise RuntimeError("RS preparation interrupted")

    # Scene synchronization can temporarily hide a missing software helper.
    # Track only helpers observed offline from the first check onward.
    waiting_helpers = {"tasks", "vision"} if approved else set()

    async def inspect():
        nonlocal initial
        check()
        result, initial = initial, None
        if result is None:
            result = await asyncio.to_thread(ctx.tools.call, "lerobot.manipulation.services", {})
        check()
        services = result.get("services")
        if not services:
            raise RuntimeError("RS status unavailable")
        progress["connected"] = {k: services[k].get("connected") is True
                                 for k in ("controller", "planning", "workcell", "tasks", "vision")}
        try:
            need = _inspect(services)
            progress["restore_owner_pid"] = services["controller"].get("restore_owner_pid")
            if services["controller"].get("measured_start_pending") is True:
                progress["measured_start_pending"] = True
            else:
                progress.pop("measured_start_pending", None)
            waiting_helpers.intersection_update(k for k in ("tasks", "vision")
                                                if services[k].get("connected") is False)
        except RuntimeError:
            waiting_helpers.clear()
            # Let the existing synchronization loop absorb a short transport
            # recovery. The original service check decides readiness every time.
            task_status = services["tasks"].get("status") or {}
            backend = task_status.get("backend") or {}
            # A feedback reader can outlive both MoveIt and the console.
            # Read its verified result without starting another service.
            if (state.current_experiment_spec.get("experiment_devices", {}).get("robot") == RS
                    and services["controller"].get("interrupted") and services["controller"]["connected"]
                    and services["controller"].get("enabled") is False and not task_status
                    and not services["tasks"]["connected"] and not services["planning"]["connected"]
                    and not services["vision"].get("busy")):
                from device_bridges.lerobot import owner_status
                link = await owner_status.current_recovery(ctx)
                check()
                if not link:
                    raise
                progress["link_recovery"] = link
                if link["phase"] == "handoff_required":
                    error = PlanningStartupRejected("Motor feedback restored; powered joints have no verified HOLD handoff")
                    progress.update(failure_code=error.code, outcome="not_dispatched", message=str(error))
                    raise error from None
                return "synchronizing"
            if (state.current_experiment_spec.get("experiment_devices", {}).get("robot") != RS
                    or not services["controller"].get("interrupted") or task_status.get("active_run")
                    or backend.get("busy") is not False or backend.get("unresolved")
                    or services["vision"].get("busy") or backend.get("environment") != "physical"
                    or backend.get("mode") != "planning"):
                raise
            from device_bridges.lerobot import owner_status
            link = await owner_status.current_recovery(ctx)
            check()
            if not link:
                raise
            progress["link_recovery"] = link
            if link["phase"] == "handoff_required":
                raise RuntimeError(owner_status.recovery_message(link)) from None
            return "synchronizing"
        if need == "ready" and "link_recovery" in progress:
            progress["link_recovery"] = dict(phase="ready", restored=True)
        from device_bridges.lerobot.live_platen import uses_platen
        if need == "ready" and uses_platen(task) and "platen" in services:
            progress["platen"] = services["platen"]
            if not services["platen"]["ready"]:
                return "synchronizing"
        return need

    def check_deadline(deadline):
        if monotonic() >= deadline:
            surface = progress.get("platen") or {}
            raise RuntimeError(surface.get("note") if surface.get("ready") is False
                               else "RS planning or scene did not become ready")

    async def wait(deadline):
        check_deadline(deadline)
        progress["phase"] = "synchronizing"
        await asyncio.sleep(1)

    try:
        need = await inspect()
        deadline = None
        deferred = need == "synchronizing" and bool(waiting_helpers)
        if deferred:
            deadline = monotonic() + 60
            while need == "synchronizing":
                check()
                await wait(deadline)
                need = await inspect()
            # Defer the first MAN decision only. Never turn a scene wait
            # into permission for controller startup or a newly lost helper.
            if need != "ready":
                check_deadline(deadline)
                if need not in waiting_helpers:
                    raise RuntimeError("RS service changed during preparation")
        if need not in ("ready", "synchronizing"):
            if not approved:
                raise RuntimeError("RS startup was not authorized")
            progress["phase"] = "reviewing"
            status = dict(startup_authorized=True, first_required=need, **progress["connected"])
            if need == "planning" and progress.get("measured_start_pending"):
                status["measured_start_pending"] = True
            if need == "planning" and progress.get("restore_owner_pid"):
                status.update(operation="restore_idle_owner", previous_pid=progress["restore_owner_pid"])
            decision = await select_manipulation_tool(state, ctx, "prepare_rs_services", {
                "profile_id": RS, "mtc_task": dict(task), "target": "physical",
                "status": status,
                "task_instruction": "Prepare missing planning, workcell, task and vision services for the reviewed task and verify readiness."})
            check()
            if (decision.get("status") != "accepted" or not decision.get("scope_valid")
                    or not decision.get("llm_used")):
                raise RuntimeError("MAN did not confirm current RS preparation")
            # Services may finish starting while the native decision is in flight.
            # Observe that progress without issuing a second or different start.
            observed = await inspect()
            if (observed == need == "planning" and
                    progress.get("measured_start_pending") != status.get("measured_start_pending")):
                raise RuntimeError("RS service changed during preparation")
            if observed != need:
                if observed not in ("ready", "synchronizing"):
                    raise RuntimeError("RS service changed during preparation")
                need, approved = observed, False
        else:
            approved = False
        if deadline is None:
            deadline = monotonic() + 60
        while need != "ready":
            check()
            if need == "synchronizing" or need in progress["started"]:
                await wait(deadline)
            else:
                if (not approved or (need == "planning" and progress["started"])
                        or (deferred and need not in waiting_helpers)):
                    raise RuntimeError("RS service changed during preparation")
                if deferred:
                    check_deadline(deadline)
                progress["phase"] = "starting_" + need
                with startup_scope(state.run_id, need, check):
                    result = await asyncio.to_thread(ctx.tools.call, "lerobot.manipulation.prepare_service",
                        {"service_id": need, "run_id": state.run_id, "experiment_id": state.experiment_id,
                         "confirm_live_execute": True})
                if result.get("success") is not True:
                    if (need == "planning" and result.get("service") == need and result.get("success") is False
                            and result.get("failure_code") == PlanningStartupRejected.code
                            and result.get("outcome") == "startup_failed"):
                        error = PlanningStartupRejected(result.get("message"))
                        progress.update(failure_code=error.code, outcome="startup_failed", message=str(error))
                        raise error
                    raise RuntimeError("RS startup unconfirmed: " + need)
                progress["started"].append(need)
                deadline = monotonic() + 60
            need = await inspect()
        progress["phase"] = "verifying"
    except BaseException:
        progress["phase"] = "blocked"
        raise
