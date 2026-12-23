"""Prepare a configured UTM vision runtime only within its approved Design cycle."""
import asyncio
import json
import os
from threading import Event

from device_bridges.camera_vision.tools import _reload_vision_cycle
from device_bridges.camera_vision.utm_runtime_bridge import camera_run_scope
from orchestrator.experimental_setup import atomic_write_json
from utils.test_mode_execution_profiles import is_resolved_all_virtual_bridge


TOOLS = frozenset("vision.utm_runtime." + op for op in ("status", "stop", "start"))
REQUEST = "vision_cycle_preparation"
RECEIPT = "vision_cycle_ros_reload"
APPROVAL_REASON = "Restart the configured UTM vision process and apply camera settings before Design."


class VisionPreparationHold(RuntimeError):
    """A new decision or reconciliation is needed before the stage can proceed."""


def plan_cycle_vision_runtime(state, ctx, cycle_index):
    """Inspect local policy and capability declarations without invoking a tool."""
    spec = state.current_experiment_spec or {}
    constraints = spec.get("constraints") or {}
    for values in (spec, constraints, state.run_metadata):
        if (is_resolved_all_virtual_bridge(values, mode=state.mode)
                or (values.get("execution_policy") or {}).get("vision") == "preflight_only"
                or (((values.get("test_mode_profile") or {}).get("agents") or {}).get("vision") or {}).get("device_mode") == "virtual"):
            return None
    if getattr(state.mode, "value", state.mode) == "replay":
        return None
    registered = TOOLS.intersection(getattr(getattr(ctx, "tools", None), "list_tools", lambda: ())())
    if not registered:
        return None
    if registered != TOOLS:
        raise VisionPreparationHold("Incomplete UTM vision capability registration.")
    describe = getattr(ctx.tools, "resource", lambda name: None)("vision.utm_runtime.target_digest")
    if not callable(describe):
        raise VisionPreparationHold("Registered vision tools lack a reviewable target.")
    try:
        with camera_run_scope(state):
            target = describe()
    except ValueError as exc:
        raise VisionPreparationHold("The reviewed UTM camera changed.") from exc
    if target is None:
        return None
    if not isinstance(target, str) or len(target) != 64:
        raise VisionPreparationHold("Invalid configured UTM vision target identity.")
    return {"operation": "utm_vision.restart.v1", "run_id": state.run_id, "target_digest": target,
            "loop": state.loop_count, "cycle": cycle_index}


def current_request(state):
    request = state.run_metadata.get(REQUEST)
    if (isinstance(request, dict) and request.get("run_id") == state.run_id
            and request.get("loop") == state.loop_count):
        return request
    return None


def cycle_receipt_path(run_dir, cycle_index):
    return run_dir / "runtime" / "vision_preparation" / f"cycle-{cycle_index}.json"


def require_unclaimed_local_cycle(run_dir, cycle_index):
    # A revised local-only plan cannot erase a dispatch claimed before a process restart.
    try:
        cycle_receipt_path(run_dir, cycle_index).lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise VisionPreparationHold("Cannot verify the prior vision claim. Reconciliation required.") from exc
    raise VisionPreparationHold("Earlier vision claim is absent from this route. Reconciliation required.")


def verified_cycle_receipt(path, approval_id, request):
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise VisionPreparationHold("Unreadable vision preparation receipt. Reconciliation required.") from exc
    if (not isinstance(receipt, dict) or receipt.get("approval_id") != approval_id
            or receipt.get("request") != request or receipt.get("ok") is not True
            or receipt.get("restart_verified") is not True or receipt.get("status") != "running"
            or type(receipt.get("pid")) is not int or receipt["pid"] <= 0):
        raise VisionPreparationHold("Vision preparation already claimed. Reconciliation required.")
    return receipt


async def prepare_cycle_vision_runtime(state, ctx, cycle_index, *, run_dir=None, authorize=None):
    request = plan_cycle_vision_runtime(state, ctx, cycle_index)
    if request is None and not current_request(state) and authorize is None:
        return {"ok": True, "status": "no_external_preparation"}
    if (not request or request != current_request(state) or type(cycle_index) is not int
            or cycle_index < 1 or authorize is None or run_dir is None):
        raise VisionPreparationHold("Missing bound vision preparation approval.")
    approval_id = authorize()
    if not isinstance(approval_id, str) or not approval_id:
        raise VisionPreparationHold("Vision preparation approval is no longer current.")
    legacy = state.run_metadata.get(RECEIPT) or {}
    if legacy.get("key") == [state.run_id, "cycle_start", cycle_index] and not legacy.get("approval_id"):
        raise VisionPreparationHold("An earlier vision preparation has no bound receipt. Reconciliation required.")

    path = cycle_receipt_path(run_dir, cycle_index)
    payload = {"run_id": state.run_id, "cycle_index": cycle_index, "source": "cycle_start_reload"}
    cancelled = Event()
    def dispatch():
        if cancelled.is_set() or authorize() != approval_id:
            raise VisionPreparationHold("Vision preparation approval changed before dispatch.")
        previous = legacy.get("request") or {}
        if previous.get("run_id") == state.run_id and previous.get("cycle") == cycle_index:
            # A restored run can remember completion even if the authoritative file was lost.
            return verified_cycle_receipt(path, approval_id, request)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            claim = path.open("x", encoding="utf-8")
        except FileExistsError:
            return verified_cycle_receipt(path, approval_id, request)
        # The exclusive claim survives process exit on either side of a manager call.
        # A truncated or incomplete receipt blocks re-entry, even with a new approval.
        with claim:
            json.dump({"approval_id": approval_id, "request": request, "status": "outcome_unknown"}, claim)
            claim.flush()
            os.fsync(claim.fileno())
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

        previous_pid = None
        def call(op):
            nonlocal previous_pid
            if cancelled.is_set() or authorize() != approval_id:
                raise VisionPreparationHold("Vision preparation interrupted. Reconciliation required.")
            command = {**payload, "managed_only": True, "expected_target": request["target_digest"]}
            if op == "stop":
                command["expected_pid"] = previous_pid
            with camera_run_scope(state):
                result = ctx.tools.call("vision.utm_runtime." + op, command)
            if op == "status":
                previous_pid = result.get("pid")
            return result
        result = _reload_vision_cycle((state.run_id, cycle_index, approval_id),
                                      lambda: call("stop"), lambda: call("start"), lambda: call("status"))
        if result.get("ok") is not True or result.get("restart_verified") is not True:
            raise VisionPreparationHold(result.get("failure_code") or "Vision preparation outcome unknown.")
        receipt = {**result, "approval_id": approval_id, "request": request}
        atomic_write_json(path, receipt)
        return receipt

    try:
        result = await asyncio.to_thread(dispatch)
    except asyncio.CancelledError:
        cancelled.set()
        raise
    except VisionPreparationHold:
        raise
    except Exception as exc:
        raise VisionPreparationHold(f"Vision preparation outcome unknown ({type(exc).__name__}). Reconciliation required.") from exc
    if authorize() != approval_id:
        raise VisionPreparationHold("Approval changed. Check the recorded vision preparation outcome.")
    state.run_metadata[RECEIPT] = result
    return result
