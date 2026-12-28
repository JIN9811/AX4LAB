"""Opportunistic CPU work on a detached design, before release of any device."""
from copy import deepcopy
from time import perf_counter

from orchestrator.state import Mode, Stage
from utils.compute_pool import offload_wait, run_tool_steps_async
from utils.printing_requirements import digest
from utils.workcell_prediction import recording, store


async def prepare(worker, spec, route):
    """Warm deterministic steps only. A miss or unavailable provider leaves the graph unchanged."""
    start = perf_counter()
    report = dict(geometry="deferred", slicing="deferred", motion="deferred",
                  geometry_reused=0, slice_reused=False, motion_reused=False)
    try:
        ctx = worker._deps.agent_context
        if not hasattr(ctx, "workcell_preparation") or spec.get("existing_specimen"):
            return report
        source = worker._state
        if source.mode == Mode.LIVE:
            from app.specimen_pipeline import pin
            pinned = pin(spec, route)
        elif source.mode == Mode.TEST:
            pinned = dict(deepcopy(spec), printer_profile_id=route["printer"])
        else:
            return report

        def active():
            owner = getattr(ctx, "owner_current_state", None)
            return (worker._state is source and (not owner or owner() is source)
                    and not (source.is_paused or source.stop_requested or source.safe_stop_requested
                             or source.emergency_stop_requested))

        if not active():
            return report
        state = source.model_copy(deep=True)
        state.stage = Stage.SPECIMEN
        state.current_experiment_spec = pinned
        for key in ("equipment_result", "specimen_result", "specimen_fabricated", "fabrication_report"):
            state.run_metadata.pop(key, None)
        motion = dict(report=report, recording=True)
        try:
            from agents.manipulation.transfer_plan import prepare_motion
            with recording(motion):
                report["motion"] = await offload_wait(prepare_motion, state, ctx)
            if active():
                motion.pop("recording")
                store(ctx, state, "manipulation", motion)
        except Exception as exc:
            report["motion_error"] = type(exc).__name__
        if not active():
            return report

        from agents.specimen.agent import SpecimenMakingAgent
        data = dict(report=report, recording=True, geometry={}, spec=digest(pinned))
        geometry_start = perf_counter()
        with recording(data):
            steps = SpecimenMakingAgent()._prepare_fabrication_steps(state, ctx, geometry_only=True)
            geometry = await run_tool_steps_async(steps, ctx.tools, state)
            if not isinstance(geometry, dict) or not active():
                return report
            report["geometry"] = "prepared"
            report["geometry_s"] = round(perf_counter() - geometry_start, 4)
            slice_start = perf_counter()
            data["launcher_failures"] = ctx.workcell_preparation.setdefault(
                ("slicer", state.run_id, state.experiment_id), {})
            try:
                from device_bridges.printer_fleet.predictive_slice import prepare_slice
                result = await offload_wait(lambda: prepare_slice(worker._bound_printer(None), state, geometry))
                report["slicing"] = "prepared" if result else "unavailable"
            except Exception as exc:
                report["slice_error"] = type(exc).__name__
            finally:
                report["slicing_s"] = round(perf_counter() - slice_start, 4)
                data.pop("launcher_failures", None)
        if active():
            data.pop("recording")
            store(ctx, state, "specimen", data)
    except Exception as exc:
        # Predictions are optional. Dispatch still runs the original graph with current inputs.
        report["error"] = type(exc).__name__
    finally:
        report["elapsed_s"] = round(perf_counter() - start, 4)
    return report
