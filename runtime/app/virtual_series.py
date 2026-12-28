"""Run independent virtual fabrication stages concurrently and test their outputs in order."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone

from app import virtual_checkpoint
from experiments.workcell_model import coordinates
from app.specimen_pipeline import project
from app.workcell_lanes import fabrication_peer as _second_lane, next_release, settings_for
from device_bridges.printer_fleet.dispatch import snapshot
from experiments.specimen_queue import has_lookahead, independent_slot
from orchestrator.workcell_scheduler import WorkcellCoordinator
from utils.test_mode_execution_profiles import AGENT_POLICY_KEYS, is_resolved_all_virtual_bridge


def all_virtual(spec, state):
    return (is_resolved_all_virtual_bridge(spec, mode=state.mode)
            and all(spec.get("execution_policy", {}).get(k) == "preflight_only" for k in AGENT_POLICY_KEYS.values())
            and not spec.get("allow_test_printer_live") and not spec.get("allow_test_equipment_live"))


def parallel_virtual(constraints, state):
    return constraints.get("parallel_printers") == 2 and all_virtual(constraints, state)


def _routes(owner):
    manager = owner._bound_printer(None)
    selection = snapshot(manager)
    profiles = [manager.config.profile(key) for key in selection["allowed_profile_ids"]]
    routes = []
    for profile in profiles:
        if profile.enabled and profile.station and not any(r["station"] == profile.station for r in routes):
            routes.append(dict(printer=profile.profile_id, station=profile.station))
        if len(routes) == 2:
            return routes
    raise ValueError("Select two printer profiles with independent stations for parallel virtual fabrication.")


def _now():
    return datetime.now(timezone.utc).isoformat()


async def run(owner, first, constraints, total, *, checkpoint=None):
    """Use the installed graph for both lanes. Only the main owner advances the shared tail."""
    state = owner._state
    meta = state.run_metadata
    routes = _routes(owner)
    settings = settings_for(owner)
    # Resume the same reservation owner, even with out-of-order accepted results.
    if checkpoint is not None:
        first = first or state.current_experiment_spec
    coordinated = (
        settings.get("policy") == "coordinated"
        and total > 1 and all_virtual(first, state)
        and (independent_slot(meta.get("orchestrator_design_contract") or {}, 0)
             or (meta.get("orchestrator_design_contract") or {}).get("phase") in ("initial_design", "acquisition"))
        and getattr(owner._deps.agent_context, "force_real_llm_in_test", False)
    )
    root = getattr(getattr(owner, "_paths", None), "memory_root", None)
    coordinator = WorkcellCoordinator(state, routes, settings if coordinated else None, memory_root=root)
    await coordinator.start(first, total)
    agents, equipment = coordinator.agents, coordinator.equipment
    plan = dict(limit=total, width=2)
    rows = []
    static = owner._closed_loop_static_design_constraints(constraints)
    meta.pop("_planning_workflow_controls_reset", None)

    def check():
        if (owner._state is not state or state.is_paused or state.stop_requested or state.safe_stop_requested
                or state.emergency_stop_requested or owner._active_safety_sources()):
            raise RuntimeError("Virtual campaign interrupted by workflow controls.")

    def show():
        project(state, plan, rows)
        view = meta["specimen_pipeline"]
        view["virtual"] = True
        coordinator.update(view, rows)

    def reserve(worker, spec):
        check()
        if not all_virtual(spec, worker._state):
            raise ValueError("Both printer lanes require the all-virtual test profile.")
        n = len(rows) + 1
        route = coordinator.rank(equipment.available(rows), spec, n)[0]
        contract = worker._state.run_metadata.get("orchestrator_design_contract") or {}
        spec = deepcopy(spec)
        spec["printer_profile_id"] = route["printer"]
        row = dict(n=n, route=route, status="sending", spec=spec, timing={},
                   design=coordinates(spec, contract))
        rows.append(row)
        show()
        return row

    async def fabricate(worker, row):
        check()
        row["status"] = "printing"
        row["timing"]["fabrication_started"] = _now()
        show()
        result = await worker._run_planning_specimen_stage(row["spec"], defer_wait=True)
        packet = result["specimen"]
        if result.get("pending") or packet.get("printer_path") != "virtual_bridge":
            raise RuntimeError("Virtual printer did not return its fabrication receipt.")
        selected = (packet.get("selected_printer") or {}).get("profile_id")
        if selected != row["route"]["printer"] or packet.get("specimen_id") != row["spec"]["specimen_id"]:
            raise RuntimeError("Virtual fabrication receipt does not match the reservation.")
        row.update(status="ready", packet=packet)
        row["timing"]["fabrication_finished"] = _now()
        show()

    async def design(worker, previous):
        n = len(rows) + 1
        worker._state.loop_count = n - 1
        with agents.stage("design", n, background=worker is not owner):
            return await worker._run_planning_design_stage(previous_spec=previous, design_constraints=static,
                cycle_index=n, total_cycles=total, emit_handoff=True)

    next_stage = None
    if checkpoint is not None:
        # The transport, routes and run identity must still match the saved queue.
        if (checkpoint["run_id"] != state.run_id or constraints.get("parallel_printers") != 2
                or not all_virtual(state.current_experiment_spec, state)):
            raise ValueError("Virtual reservations belong to a different campaign.")
        rows.extend(checkpoint["rows"])
        next_stage = checkpoint["stage"]
        active = [r for r in rows if r["status"] == "testing"]
        if (len(active) > 1 or (active and active[0]["spec"]["specimen_id"]
                != state.current_experiment_spec["specimen_id"]) or any(
                    r["status"] != "accepted" and (r["route"] not in routes or not all_virtual(r["spec"], state))
                    for r in rows)):
            raise ValueError("The active virtual reservation has changed.")

    # Only the owner tests specimens. A peer may finish printing while the
    # owner runs the shared tail, but must never publish a second observation.
    jobs = []

    def launch(worker, spec):
        row = reserve(worker, spec)
        task = agents.start("fabrication", row["n"], lambda: fabricate(worker, row), background=worker is not owner)
        jobs.append((worker, row, task))

    async def fill(peer, previous):
        launch(peer, await design(peer, previous))

    async def prepared_fill(peer, previous):
        launch(peer, await release.prepared_design(lambda: design(peer, previous)))

    previous = (checkpoint or {}).get("previous")
    draft = None

    async def restore(worker, row):
        # A ready packet is already a receipt. Only unfinished virtual work can be recomputed.
        if row["status"] != "ready":
            await fabricate(worker, row)

    try:
        if checkpoint is not None:
            if active:
                jobs.append((owner, active[0], None))
            for pending in rows:
                if pending["status"] in ("accepted", "testing"):
                    continue
                peer = _second_lane(owner, state)
                peer._state.run_metadata.update(checkpoint["pending"][pending["n"]])
                peer._state.loop_count = pending["n"] - 1
                task = agents.start("restore", pending["n"], lambda w=peer, r=pending: restore(w, r))
                jobs.append((peer, pending, task))
            show()
            meta.pop(virtual_checkpoint.KEY, None)
        while jobs or len(rows) < total:
            check()
            if not jobs:
                spec = first if not rows else await design(owner, previous)
                # Either receipt may win. Keep the first fabrication isolated too,
                # so a late first receipt cannot overwrite the active test state.
                worker = _second_lane(owner, state, use_proposal=True) if coordinator.adaptive else owner
                launch(worker, spec)
                if len(rows) < total and independent_slot(meta["orchestrator_design_contract"], len(rows)):
                    peer = _second_lane(owner, state)
                    launch(peer, await design(peer, spec))
            elif next_stage is None and len(jobs) == 1 and has_lookahead(state):
                # Capture the freshly accepted proposal before installing the
                # older peer's design report on the main graph.
                peer = _second_lane(owner, state, use_proposal=True)
                draft = agents.start("refill", len(rows)+1, lambda w=peer, p=previous: fill(w, p), background=True)

            if coordinator.adaptive and len(jobs) > 1 and next_stage is None:
                # Wake on either receipt, and choose only among completed jobs.
                await asyncio.wait([job[2] for job in jobs], return_when=asyncio.FIRST_COMPLETED)
                for _, _, finished in jobs:
                    if finished.done():
                        finished.result()
                ready = [r for _, r, t in jobs if t.done()]
                pending_tasks = {r["n"]: t for _, r, t in jobs if not t.done()}
                window = await coordinator.pickup_window(ready, pending_tasks)
                if window:
                    peer, seconds = window
                    await asyncio.wait([pending_tasks[peer]], timeout=seconds)
                    check()
                    for task in pending_tasks.values():
                        if task.done():
                            task.result()
                    ready = [r for _, r, t in jobs if t.done()]
                if ready:
                    for r in ready:
                        r["changed"] = r["timing"]["fabrication_finished"]
                    chosen = await coordinator.pickup(ready)
                    jobs.sort(key=lambda entry: entry[1] is not chosen)
            worker, row, task = jobs[0]
            if task is not None:
                await agents.join(task)
            jobs.pop(0)
            check()
            n = row["n"]
            state.loop_count = n - 1
            previous = row["spec"]
            release = None
            if coordinated and len(jobs) == 1 and draft is None and len(rows) < total:
                release = next_release(owner, coordinator, row, prepared_fill,
                                       prepare=lambda peer, spec, n: design(peer, spec))
            equipment.begin(row)
            if worker is not owner:
                owner._clear_previous_specimen_tail_state(previous["specimen_id"])
                source = worker._state.run_metadata
                # The peer recorded this printer evaluation in its isolated graph.
                # Keep it alongside the main lane's receipt, separate from SEA.
                receipt = row["packet"].get("experiment_evaluation") or {}
                if receipt.get("evaluation_id") and not any(
                        entry.get("evaluation_id") == receipt["evaluation_id"]
                        for entry in state.experiment_evaluations):
                    state.experiment_evaluations.append(deepcopy(receipt))
                for key in virtual_checkpoint.HANDOFF:
                    if key in source:
                        meta[key] = source[key]
            state.current_experiment_spec = previous
            row["status"] = "testing"
            row.setdefault("timing", {}).setdefault("testing_started", _now())
            show()
            owner._store_planning_resume_context(goal=state.active_goal, current_spec=previous,
                design_constraints=static, cycle_index=n, total_cycles=total, phase="tail")
            if next_stage is None:
                await owner._finish_planning_specimen(previous, row["packet"], None)
            options = {"resume_stage": next_stage} if next_stage is not None else {}
            if draft is not None:
                options["pending_design"] = draft
            if release is not None:
                options["printer_release"] = release
            completed = meta["specimen_pipeline"]["completed"] + 1
            with agents.stage("shared_tail", n):
                tail = await owner._run_planning_loop_tail(previous, cycle_index=completed, total_cycles=total, **options)
            next_stage = None
            if not tail.get("ok") or (tail.get("decision") != "continue" and not tail.get("planned_final_stop")):
                return tail
            if release is not None:
                await release.settle()
            if draft is not None:
                await agents.join(draft)
                draft = None
            equipment.finish()
            observation = (meta.get("bo_agent") or {}).get("catalog_observation") or {}
            if (observation.get("specimen_id") == previous["specimen_id"]
                    and observation.get("ordinal") == n and observation.get("run_id") == state.run_id):
                row["catalog_observation"] = deepcopy(observation)
            row.update(status="accepted", changed=completed, accepted_order=completed)
            row["timing"]["accepted_at"] = _now()
            show()
            await owner.emit_runtime_event(event_type="virtual_series_progress",
                message=f"Virtual series completed {completed}/{total}", payload=deepcopy(meta["specimen_pipeline"]))
            if coordinator.adaptive and completed == total:
                state.loop_count = completed
            row["spec"] = {key: previous.get(key) for key in ("specimen_id", "geometry_type")}
            row.pop("packet", None)
        return tail
    finally:
        await coordinator.close()
        if rows and owner._state is state:
            show()
            virtual_checkpoint.capture(state, rows, {r["n"]: w for w, r, _ in jobs}, previous)
