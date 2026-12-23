"""MAN lifecycle adapter for a single, already settled RS communication latch.

Only the existing planning owner performs hardware checks and service calls.
Observation never imports the planning CLI or changes lifecycle state.
"""
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
from pathlib import Path
import re
import sys
import time
from types import ModuleType
from uuid import uuid4

_SIDES = ("left", "right")
_MISSED_STATUS = re.compile(r"(left|right): (Motor [1-7] on can[0-9]+: no fresh mode 2 status)")


class RecoveryError(RuntimeError):
    def __init__(self, evidence):
        self.evidence = evidence
        super().__init__(f"{evidence['step']}: {evidence['reason']}")


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _paths(provider):
    paths = provider.paths
    root = Path(paths.runtime_root).resolve(strict=True)
    state = Path(paths.state_root).resolve(strict=True)
    _check((root / "tools/planning.py").is_file() and state.is_dir(), "Planning profile unavailable")
    return root, state


def _planning(paths):
    """Load only the selected profile's lifecycle client, never the command-line main."""
    root, _ = paths
    # Bind relative imports to this provider's runtime, not an installed
    # tools package or another device profile in the web server.
    name = "_ax4lab_rebot_" + uuid4().hex
    package = ModuleType(name)
    package.__path__ = [str(root)]
    spec = spec_from_file_location(name + ".tools.planning", root / "tools/planning.py")
    module = module_from_spec(spec)
    sys.modules[name] = package
    try:
        spec.loader.exec_module(module)
    finally:
        # Standalone Rebot's planning.py prepends ROOT to sys.path.
        if sys.path and sys.path[0] == str(root):
            sys.path.pop(0)
        for key in tuple(sys.modules):
            if key == name or key.startswith(name + "."):
                sys.modules.pop(key, None)
    return module


def _vector(values, size):
    return (isinstance(values, list) and len(values) == size
            and all(type(v) in (int, float) and math.isfinite(v) for v in values))


def _settled(s):
    # Same 1 second status and 100 ms motor feedback limits as Rebot.
    _check(s["lifecycle"] == "session_v1" and s["controller_running"] is True
           and type(s["pid"]) is int and s["pid"] > 1 and 0 <= time.time() - s["timestamp"] < 1
           and s["planning_support"] is True and s["gravity_compensation"] is True
           and s["manual_enable"] is True, "Stale or incompatible planning owner")
    _check(not s["local_trajectories"] and s["local_trajectory"] is False
           and s["teaching_rearm"] is False and s["recovery_rearm"] is False
           and s["recovery"]["busy"] is False and s["recovery"]["phase"] == "IDLE"
           and s["motor_fault_incident"] is None and s["feedback_errors"] == {}
           and all(s["tracking"][arm] is False and s["vr_allowed"][arm] is False
                   and s["teaching"][arm]["phase"] == "HOLD" and _vector(s["raw"][arm], 7)
                   and not s["isolated_motors"].get(arm) for arm in _SIDES),
           "Motor feedback, recovery or motion interlock is not clear")


def _supported(s, released=None):
    required = [arm for arm in _SIDES if arm != released]
    # Releasing one bank retires its gravity blend. The aggregate ready
    # flag then becomes false even though the peer still has fresh support.
    gravity = s["gravity_ready"] is True
    if released and "gravity_ready_by_side" in s:
        gravity = all(s["gravity_ready_by_side"].get(arm) is True for arm in required)
    _check(s["enabled"] is True and s["released_sides"] == ([] if not released else [released])
           and gravity
           and not s["gravity_rearm"] and not s["gravity_waiting"]
           and all(s["isolated_motors"][arm] == [] and _vector(s["support_torque"][arm], 6)
                   and s["commanded_velocity"][arm] == [0.] * 6
                   and 0 <= s["control_timing"]["arms"][arm]["feedback_age_ms"] <= 100
                   for arm in required), "Expected idle, supported HOLD on " + ", ".join(required))


def _reset_scope(s, side):
    # Only the original session_v1 packet has neither capability field.
    if "single_arm_reset" not in s and "off_unconfirmed" not in s:
        return "both"
    _check(s.get("single_arm_reset") is True and s.get("off_unconfirmed") == [],
           "Single-arm reset unavailable or OFF status unconfirmed")
    return side


def _identity(s):
    # A live owner can now reconcile a lost ACK in place. Never compete with
    # that operation by starting the legacy, operator-supported torque cycle.
    link = s.get("link_recovery") or {}
    _check(not s.get("link_recovery_blocked") and link.get("phase") not in
           {"confirming_hold", "waiting_feedback", "confirming", "reconnected"},
           "Motor owner is reconciling feedback or has vetoed link recovery")
    match = _MISSED_STATUS.fullmatch(s["fault"])
    _check(match, "Not a single running-mode communication timeout")
    side, detail = match.groups()
    first = s["first_fault_timing"]
    _check(s["side_errors"] == {side: detail} and set(first) == {side}
           and first[side]["error"] == detail and 0 < first[side]["timestamp"] <= s["timestamp"],
           "Additional or changed motor fault")
    identity = dict(controller_pid=s["pid"], fault=s["fault"], first_fault_timestamp=first[side]["timestamp"], side=side)
    # The approval fingerprints this packet. A downgrade before recover() must
    # invalidate that approval, not widen a one-arm request to the legacy pair.
    if _reset_scope(s, side) == side:
        identity["reset_side"] = side
    return identity


def inspect(provider):
    """Read the local heartbeat without opening ROS, CAN or a service client."""
    try:
        _, root = _paths(provider)
        state = json.loads((root / "hardware-sink-status.json").read_text())
        _settled(state)
        _supported(state)
        _check(state["hold_requested"] is True, "No latched hold")
        return _identity(state)
    except Exception as exc:
        raise RecoveryError(dict(status="ineligible", step="inspect", completed=[], reason=str(exc))) from exc


def _verify(s, identity, phase):
    _settled(s)
    _check(s["pid"] == identity["controller_pid"], "Controller replaced")
    target = identity.get("reset_side", "both")
    _check(_reset_scope(s, identity["side"]) == target, "Controller reset scope changed")
    if phase in ("initial", "torque-off"):
        _check(_identity(s) == identity, "Latched fault changed")
    else:
        _check(s["fault"] == "" and s["side_errors"] == {} and s["first_fault_timing"] == {},
               "Fault remains or another fault was latched")
    if phase in ("torque-off", "reset-errors"):
        if target == "both":
            _check(s["enabled"] is False and s["released_sides"] == list(_SIDES),
                   "Both arms did not acknowledge OFF")
        else:
            _supported(s, released=target)
    else:
        _supported(s)
    armed = phase == "rearm"
    _check(s["hold_requested"] is (not armed) and (not armed or s["vr_mode"] == "TELEOP"),
           "Unexpected planning HOLD state")


def recover(provider, identity, *, guard, confirmed):
    """Run exactly once inside the caller's reviewed MAN reservation, never start an owner."""
    evidence = dict(status="blocked", step="admission", completed=[], attempted=[], hold_verified=False, armed=False)
    try:
        _check(confirmed is True and callable(guard) and guard() is True, "MAN approval or reservation missing")
        _check(identity == inspect(provider), "Confirmation belongs to another fault")
        identity = dict(identity)
        evidence["identity"] = identity
        paths = _paths(provider)
        plan = _planning(paths)
        _check((plan.ROOT.resolve(), plan.RUNTIME.resolve()) == paths
               and plan.STATUS == paths[1] / "hardware-sink-status.json", "Planning and provider roots differ")
        with plan.lifecycle_lock():
            return _recover_locked(plan, provider, paths, identity, guard, evidence)
    except Exception as exc:
        evidence.update(status="unverified" if evidence["attempted"] else "blocked", reason=str(exc))
        raise RecoveryError(evidence) from exc


def _recover_locked(plan, provider, paths, identity, guard, evidence):
    phase = "initial"
    target = identity.get("reset_side", "both")

    def current():
        _check(_paths(provider) == paths and owner.owners() == [identity["controller_pid"]]
               and owner.container_running() and guard() is True, "Planning owner or MAN reservation changed")
        state = owner.state(True)
        _verify(state, identity, phase)
        return state

    def next_frame(prior, after):
        def read():
            state = owner.state(True)
            if state["timestamp"] <= after or state["feedback_frames"] <= prior["feedback_frames"]:
                return None
            return state
        return plan.wait_for(read, 5)

    def send(op):
        nonlocal phase
        evidence["step"] = op
        previous = current()
        evidence["attempted"].append(op)
        # The owner verifies actual OFF modes before clearing the selected bank.
        # Never retry against the pair after a single-arm service refusal.
        owner.service(op, target)
        state = next_frame(previous, time.time())
        if op == "torque-on":
            def supported():
                s = owner.state(True)
                _settled(s)
                _check(_reset_scope(s, identity["side"]) == target, "Controller reset scope changed")
                _check(s["pid"] == identity["controller_pid"] and not s["fault"], "HOLD recovery failed")
                return s if s["gravity_ready"] else None
            state = plan.wait_for(supported, 5)
        _verify(state, identity, op)
        evidence["completed"].append(op)
        evidence["feedback_at"] = state["timestamp"]
        phase = op

    class CurrentOwner(plan.Manager):
        # Manager.resume checks both arms, busy searches and gravity. Its default
        # rearm() can restart MoveIt for an out-of-bounds model. Never do so here.
        def rearm(self):
            model = self.model_status()
            if model["valid"] is not True:
                evidence["reason"] = "Planning model incompatible with current HOLD"
                return
            send("rearm")

    owner = CurrentOwner()
    initial = current()
    _verify(next_frame(initial, initial["timestamp"]), identity, phase)
    send("torque-off")
    send("reset-errors")
    send("torque-on")
    evidence["step"] = "rearm"
    current()
    owner.resume()
    current()
    armed = phase == "rearm"
    _check(armed or evidence.get("reason"), "No planning acknowledgement")
    evidence.update(status="armed" if armed else "hold", hold_verified=True, armed=armed)
    return evidence
