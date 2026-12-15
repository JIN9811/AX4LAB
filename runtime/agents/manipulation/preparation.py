"""MAN's single, run-authorized service proposal. This never submits a robot task."""
import asyncio
from time import monotonic

from agents.manipulation.decision import select_manipulation_tool
from device_bridges.lerobot.saved_runs import startup_scope
from experiments.device_selection import RS
from orchestrator.state import Mode


def _inspect(services):
    controller, planning, tasks, vision = (services[k] for k in ("controller", "planning", "tasks", "vision"))
    console = tasks.get("status") or {}
    backend = console.get("backend") or {}
    if (console.get("active_run") or backend.get("recovery_required") or backend.get("unresolved")
            or backend.get("busy") or vision.get("busy") or controller.get("interrupted")
            or (controller["connected"] and controller.get("enabled") is not True)
            or (tasks["connected"] and (backend.get("mode") != "planning"
                                       or backend.get("environment") != "physical"))):
        raise RuntimeError("RS is busy, inhibited or bound to another environment")
    if not controller["connected"]:
        if (planning["connected"] or backend.get("connected") or vision["connected"]
                or controller.get("state") not in ("stale", "unavailable")
                or planning.get("state") not in ("stale", "unavailable")
                or (planning.get("lifecycle") or {}).get("phase") in ("starting", "starting_services", "stopping")):
            raise RuntimeError("RS ownership is ambiguous")
        return "planning"
    if not (planning["connected"] and planning["state"] == "connected"
            and services["workcell"]["connected"] and planning.get("revision_current")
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


async def ensure_ready(state, ctx, task, *, approved, guard):
    if state.mode != Mode.LIVE or task.get("target") != "physical" or task.get("mode") != "planning":
        raise RuntimeError("RS startup is limited to reviewed physical plans")
    progress = dict(run_id=state.run_id, phase="checking", started=[], task=dict(task))
    state.run_metadata["rs_preparation"] = progress

    def check():
        guard()
        if (progress["phase"] == "blocked" or state.mode != Mode.LIVE or state.is_paused or state.emergency_stop_requested
                or state.stop_requested or state.safe_stop_requested or state.run_id != progress["run_id"]):
            raise RuntimeError("RS preparation interrupted")

    async def inspect():
        check()
        result = await asyncio.to_thread(ctx.tools.call, "lerobot.manipulation.services", {})
        check()
        services = result.get("services")
        if not services:
            raise RuntimeError("RS status unavailable")
        progress["connected"] = {k: services[k].get("connected") is True
                                 for k in ("controller", "planning", "workcell", "tasks", "vision")}
        return _inspect(services)

    try:
        need = await inspect()
        if need not in ("ready", "synchronizing"):
            if not approved:
                raise RuntimeError("RS startup was not authorized")
            progress["phase"] = "reviewing"
            decision = await select_manipulation_tool(state, ctx, "prepare_rs_services", {
                "profile_id": RS, "mtc_task": dict(task), "target": "physical",
                "status": dict(startup_authorized=True, first_required=need, **progress["connected"]),
                "task_instruction": "Prepare missing planning, task and vision services only. Do not run the task."})
            check()
            if (decision.get("status") != "accepted" or not decision.get("scope_valid")
                    or not decision.get("llm_used") or await inspect() != need):
                raise RuntimeError("MAN did not confirm current RS preparation")
        else:
            approved = False
        deadline = monotonic() + 60
        while need != "ready":
            check()
            if need == "synchronizing" or need in progress["started"]:
                if monotonic() >= deadline:
                    raise RuntimeError("RS planning or scene did not become ready")
                progress["phase"] = "synchronizing"
                await asyncio.sleep(1)
            else:
                if not approved or (need == "planning" and progress["started"]):
                    raise RuntimeError("RS service changed during preparation")
                progress["phase"] = "starting_" + need
                with startup_scope(state.run_id, need, check):
                    result = await asyncio.to_thread(ctx.tools.call, "lerobot.manipulation.prepare_service",
                        {"service_id": need, "run_id": state.run_id, "experiment_id": state.experiment_id,
                         "confirm_live_execute": True})
                if result.get("success") is not True:
                    raise RuntimeError("RS startup unconfirmed: " + need)
                progress["started"].append(need)
                deadline = monotonic() + 60
            need = await inspect()
        progress["phase"] = "verifying"
    except BaseException:
        progress["phase"] = "blocked"
        raise
