"""Defer MAN service startup for an already staged, reviewed single-specimen park."""
import asyncio
import math
from datetime import datetime, timezone

from agents.manipulation.preparation import _inspect
from agents.vision.pickup import _cleared_scope
from app import workcell_review as wc
from device_bridges.lerobot import owner_status
from experiments.device_selection import RS
from experiments.resource_claims import action_key
from experiments.transfer_mass import WEIGH
from experiments.workcell import Workcell
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode, Stage


def eligible(state, spec, inputs):
    plan = inputs.get("schedule") or {}
    review = spec.get("workcell_transfer_review") or {}
    setting = (state.run_metadata.get("experimental_setup_source") or {}).get("settings") or {}
    finish = setting.get("settings.printer.autoejection") or {}
    return (state.mode == Mode.LIVE and state.loop_count == 0 and getattr(state, "stage", None) == Stage.SPECIMEN
            and (state.run_metadata.get("planning_cycle_contract") or {}).get("total_cycles") == 1
            and not state.run_metadata.get("specimen_pipeline")
            and inputs.get("existing_specimen") is True and spec.get("existing_specimen") is True
            and inputs.get("pickup_sequence") == review.get("pickup_sequence") == "staged_before_start"
            and finish.get("target") == spec.get("printer_profile_id")
            and (finish.get("values") or {}).get("post_print_action") == "lower_bed"
            and plan.get("limit") == plan.get("width") == 1 and plan.get("routes") == [spec.get("fabrication_route")]
            and (inputs.get("experiment_devices") or {}).get("robot") == spec.get("lerobot_profile_id") == RS
            and (spec.get("mtc_task") or {}).get("task_id") in WEIGH)


def _parked_reader(ctx):
    """A stopped feedback reader is not a motion permit. Never enable or clear it here."""
    provider = ctx.tools.resource("lerobot.bridge").rebot_provider
    proof = owner_status.recovery_status(provider)
    if not proof or proof["phase"] != "handoff_required" or proof["restored"] is not True:
        return False
    data = owner_status.snapshot(provider)
    # Same measured joint bound as the console's home_supported. No HOLD claim.
    return (owner_status.link_progress(data) == proof and data.get("enabled") is False
            and data.get("tracking") == {"left": False, "right": False} and data.get("references") == 0
            and not data.get("commanded_velocity") and not data.get("local_trajectories")
            and not data.get("released_sides") and not data.get("off_unconfirmed")
            and not data.get("teaching_rearm") and data.get("recovery", {}).get("busy") is False
            and all(abs(q) <= math.radians(1) for side in ("left", "right") for q in data["raw"][side][:6]))


async def idle_for_printer(ctx):
    """Read ownership without requiring the unrelated ROS stack to be started."""
    result = await asyncio.to_thread(ctx.tools.call, "lerobot.manipulation.services", {})
    services = result.get("services") or {}
    if not services:
        raise RuntimeError("RS status unavailable")
    try:
        _inspect(services)
    except RuntimeError:
        controller = services["controller"]
        if not (controller.get("interrupted") and controller["connected"] and controller.get("enabled") is False
                and not services["tasks"].get("status") and not services["tasks"]["connected"]
                and not services["planning"]["connected"] and not services["vision"].get("busy")
                and not controller.get("off_unconfirmed")
                and await asyncio.to_thread(_parked_reader, ctx)):
            raise


def identity(owner, inputs):
    state = owner._state
    spec = state.current_experiment_spec
    return fingerprint([wc._scope(owner), state.loop_count, inputs, spec.get("specimen_id"),
                        spec.get("workcell_transfer_review"), spec.get("fabrication_route"),
                        spec.get("qm100t_trial"), spec.get("removal"), spec.get("cas_scale")])


def job_id(state):
    result = state.run_metadata.get("specimen_result") or {}
    receipt = result.get("printer_completion_wait") or {}
    return fingerprint([result.get("device_assignment"), receipt.get("task_id")])


def terminal(owner):
    """Check the current, job-bound FINISH and its still-reserved station."""
    state = owner._state
    scope = _cleared_scope(state)
    if (state.stage != Stage.VISION or not scope or scope.get("pickup_sequence") != "staged_before_start"
            or any(state.run_metadata.get(k) for k in ("mtc_execution", "transfer_tare", "transfer_mass"))):
        raise ValueError("Missing terminal supplied-printer handoff")
    assignment = state.run_metadata["specimen_result"]["device_assignment"]
    action = assignment["action"]
    cell = Workcell(owner._paths.memory_root)
    row = cell.active(assignment["resource"], scope["station"])
    if (not row or row["status"] != "terminal" or row["action"] != action_key(action)
            or row["digest"] != action["digest"] or row["profile_id"] != scope["printer_profile_id"]
            or row["station"] != scope["station"] or row["task_id"] != scope["print_job_id"]
            or row["resource"] != assignment["resource"] or row["revision"] != str(assignment["revision"])
            or "utm_platen" in cell.occupied() or state.run_id in cell.closures()):
        raise ValueError("Original printer assignment or workcell changed")
    with cell.transaction() as db:
        if cell._cell_busy(db, row["resource"], scope["station"]):
            raise ValueError("Printer reservation changed")
    return scope


async def prepare(owner):
    """Hold the existing Live task at the Vision boundary. Resume cannot re-enter SPC."""
    from app.rs_startup import before_fabrication, PreparationError
    state = owner._state
    stamp = state.run_metadata["rs_preparation"]["after_park"]
    original_job = job_id(state)
    while owner._state is state:
        if state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested:
            return
        if state.is_paused:
            await asyncio.sleep(.1)
            continue
        try:
            if job_id(state) != original_job:
                raise ValueError("Printer receipt changed")
            await before_fabrication(owner, state.current_experiment_spec, after_park=stamp)
            return
        except (PreparationError, ValueError, KeyError, TypeError) as exc:
            if owner._state is not state:
                break
            state.is_paused = True
            state.run_metadata["rs_preparation"].update(phase="blocked", after_park=stamp)
            reason = str(exc) if isinstance(exc, PreparationError) else "Review the completed printer handoff."
            message = f"{reason} Printer complete. Resume retries MAN preparation only."
            await owner._append_planning_message(
                dict(role="manipulation_ai", content=message, ok=False, timestamp=datetime.now(timezone.utc).isoformat()),
                event_type="planning_manipulation_result", level="ERROR", message=message)
    raise RuntimeError("Supplied workcell changed")
