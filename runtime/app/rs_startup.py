"""Connect a reviewed ORC handoff to MAN, before sending anything to a printer."""
from time import monotonic

from agents.manipulation.preparation import ensure_ready
from app import workcell_review as wc
from app.specimen_pipeline import check
from device_bridges.lerobot import saved_runs
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Stage


class PreparationError(RuntimeError):
    pass


async def before_fabrication(owner, spec):
    from app import main
    state = owner._state
    inputs = wc.run_inputs(owner)
    if "mtc_task" not in inputs:
        return
    permit, owner._rs_startup_permit = getattr(owner, "_rs_startup_permit", None), None
    scope = wc._scope(owner)
    devices = main.app.state.experiment_devices
    snap = devices.snapshot()
    scheduled = inputs["schedule"]
    trial = inputs.get("qm100t_trial")
    approved = bool(permit and permit[0] == scope[2] and permit[2] == fingerprint(inputs))
    route = spec.get("fabrication_route") or {}

    def guard():
        check(owner, state)
        for source in (spec, state.run_metadata):
            policy = source.get("execution_policy")
            if policy and (not isinstance(policy, dict) or policy.get("manipulation") != "execute"):
                raise PreparationError("The selected execution policy does not permit RS startup.")
        if owner._is_planning_test_spec(spec) or spec.get("dry_run", False) is not False:
            raise PreparationError("A test cannot authorize RS startup.")
        if (wc._scope(owner) != scope or wc.run_inputs(owner) != inputs
                or (approved and monotonic() >= permit[1])
                or inputs.get("device_revision") != snap["revision"]
                or devices.snapshot()["revision"] != snap["revision"]
                or not snap["roles"]["robot"]["policy_matches"]
                or wc.selection(owner._paths.memory_root) != inputs["experiment_devices"]
                or wc.requirements(owner) != (True, bool(trial))
                or route not in scheduled["routes"] or route["task"] != spec.get("mtc_task")
                or spec.get("specimen_size_mm") != inputs["size"]
                or wc.scale_binding(owner) != inputs["cas_scale"]):
            raise PreparationError("The approved RS workcell changed. Review the run again.")

    async def verify(*, live):
        guard()
        view = dict(devices=inputs["experiment_devices"], issues=[])
        await wc._inspect(owner, view, devices, snap, True, bool(trial))
        if (view["issues"] or (live and view.get("preparation_required"))
                or any(r not in view["routes"] for r in scheduled["routes"])
                or (scheduled.get("removal") and scheduled["removal"] != view.get("removal"))
                or (trial and trial["flow_digest"] != view.get("flow_digest"))):
            raise PreparationError("Check the live RS routes, task revisions, scale and test method.")
        guard()

    try:
        await verify(live=not approved)
        ctx = owner._execution_context_for_owner("manipulation_agent", Stage.MANIPULATION)
        await ensure_ready(state, ctx, route["task"], approved=approved, guard=guard)
        await verify(live=True)
        for lane in scheduled["routes"]:
            await saved_runs._check_pickup_task(saved_runs.Binding.model_validate(lane["task"]))
        guard()
        state.run_metadata.setdefault("rs_preparation", {})["phase"] = "ready"
    except Exception as exc:
        progress = state.run_metadata.setdefault("rs_preparation", {})
        progress.update(phase="blocked", run_id=state.run_id)
        if isinstance(exc, PreparationError):
            raise
        raise PreparationError("MAN could not confirm RS readiness. Check planning, task console and vision.") from exc
