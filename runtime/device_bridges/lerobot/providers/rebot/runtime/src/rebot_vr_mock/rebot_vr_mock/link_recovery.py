"""Recover the planning owner's CAN transport without issuing motor commands."""
import math
import os
import re
import time
from copy import deepcopy

from .hardware_sink import SIDES
from .hardware_hold import HoldSession, GAINS, resume_target
from .hardware_observation import POSITION_TIMEOUT
from .rs_status import StatusTimeout
from .gripper_width import open_position
from .side_identity import ADAPTER_SERIALS

# A control handoff and a transport outage have different lifetimes. Keep a
# non-empty readiness reason for older clients until the owner is attached.
HANDOFF_REQUIRED = 'HOLD handoff required for running motors'


def awaiting_handoff(node):
    receipt = node.link.history
    return (node.fault == HANDOFF_REQUIRED and not node.side_errors and not node.first_fault_timing
            and isinstance(receipt, dict) and receipt.get("phase") == "feedback_restored"
            and receipt.get("restored") is True and not node.link.reported_fault
            and retained_feedback_gap(receipt.get("fault"), receipt.get("first_fault_timing"),
                                      receipt.get("side_errors"), new_reader=True))


# These are the complete wire errors emitted by RSStatus, Linux and motorbridge.
# In particular a reply reporting another mode is NOT a lost acknowledgement.
_MISSING = re.compile(r"Motor [1-7](?:, [1-7])* on can[0-9]+: no fresh mode 2 status")
_SINGLE_ARM = re.compile(r"Motor ([1-6]) on (can[0-9]+): no fresh mode 2 status")
# Only reads made by PositionReader (position) and GripperSession (speed).
# This classification is local to a retained control session. It cannot
# authorize a torque cycle, a reader rebind, or adoption by a new owner.
_READ_TIMEOUT = re.compile(
    r"robstride_get_param_f32_host_id failed: parameter 0x(?:7019|701[Bb]) "
    r"not received within 100ms for host_id 0x[Ff][Dd]"
)
_READ_QUEUE_FULL = re.compile(
    r"robstride_get_param_f32_host_id failed: socketcan write failed: "
    r"No buffer space available \(os error 105\)"
)
_STALE_SAMPLE = re.compile(
    r"Stale (?:gripper feedback: age=[0-9]+[.][0-9] ms"
    r"|motor position feedback: age=[0-9]+[.][0-9] ms, loop_gap=[0-9]+[.][0-9] ms)"
)
_REMOVED = re.compile(
    r"(?:\[Errno (?:6|19|100)\] (?:No such device(?: or address)?|Network is down)"
    r"|(?:robstride_get_param_f32_host_id|send_mit) failed: socketcan write failed: "
    r"(?:No such device(?: or address)?|Network is down) \(os error (?:6|19|100)\)"
    r"(?: \(hint: can device/address is unavailable; check USB-CAN adapter and `ip link show`\))?)"
)


def link_error(text):
    return isinstance(text, str) and bool(_MISSING.fullmatch(text) or _REMOVED.fullmatch(text))


def feedback_gap(text):
    return isinstance(text, str) and any(pattern.fullmatch(text) for pattern in
                                         (_MISSING, _READ_TIMEOUT, _READ_QUEUE_FULL, _STALE_SAMPLE))


def link_incident(fault, first, errors, *, accepts=link_error):
    """A persisted controller fault may include secondary, unrelated failures."""
    if not isinstance(fault, str) or not isinstance(first, dict) or not isinstance(errors, dict):
        return False
    side, sep, message = fault.partition(": ")
    return bool(sep and side in first and set(first) == set(errors) <= set(SIDES)
                and all(isinstance(row, dict) and accepts(row.get("error")) for row in first.values())
                and first[side]["error"] == message and all(map(accepts, errors.values())))


def retained_feedback_gap(fault, first, errors, *, new_reader=False):
    """Recognize a previous reader timeout, including ACK followed by position timeout.

    A transport record may request a fresh observation, never power or motion.
    Preserve the verdict of any recorded motor, motion or non-transport failure.
    """
    def accepted(text):
        # An offline USB reader may report ENXIO after a timeout. Only a
        # replacement reader may inspect that incident. Never reuse the old
        # socket or treat a failed MIT write as a position read.
        return feedback_gap(text) or (new_reader and isinstance(text, str)
                and text.startswith("robstride_get_param_f32_host_id failed:")
                and bool(_REMOVED.fullmatch(text)))

    if not link_incident(fault, first, errors, accepts=accepted):
        return False
    for row in first.values():
        extra = row.get("subsequent", [])
        if (row.get("omitted_transitions") or not isinstance(extra, list)
                or not isinstance(row.get("timestamp"), (int, float))
                or not math.isfinite(row["timestamp"])):
            return False
        for event in [row, *extra]:
            if not isinstance(event, dict) or not accepted(event.get("error")):
                return False
            state = event.get("at_fault", {})
            if not isinstance(state, dict):
                return False
            for key in ("tracking", "allowed"):
                flags = state.get(key, {})
                if not isinstance(flags, dict) or any(flags.values()):
                    return False
            if state.get("gravity_waiting") or event.get("exception") == "MotorFault":
                return False
            failures = event.get("read_failures", [])
            if not isinstance(failures, list) or any(
                    not isinstance(r, dict) or not accepted(r.get("error")) for r in failures):
                return False
    return True


def complete_positions(raw):
    return (set(raw) == set(SIDES) and all(len(q) == 7 and
            all(type(v) in (float, int) and math.isfinite(v) for v in q) for q in raw.values()))


def fingerprint(node):
    return tuple((id(node.readers[s]), id(node.status_readers[s]), id(node.sessions.get(s)),
                  id(node.grippers.get(s))) for s in SIDES)


def idle_planning(node):
    return (not node.exit_requested and node.args.drive and node.preserve_planning_support
            and node.manual_enable and not node.local_trajectory and not node.teaching_busy()
            and not node.teaching_rearm and not node.recovery_busy() and not node.recovery.incident
            and node.recovery.status()['phase'] == 'IDLE' and not node.recovery_rearm
            and not any(node.tracking.values()) and not any(node.lease.allowed.values())
            and not getattr(node.args, "command", None))


def confirmed_hold(node):
    """Require a full, fresh, stationary, acknowledged tick in the SAME sessions."""
    return _acknowledged_arms(node) if node.gravity_ready() else None


def _acknowledged_arms(node, *, before_hold=False, received_after=None):
    if (node.feedback_errors or not complete_positions(node.raw) or node.released_sides
            or (not before_hold and not node.hold_requested) or not idle_planning(node)
            or node.gravity_waiting or node.gravity_rearm
            or set(node.sessions) != set(SIDES) or set(node.grippers) != set(SIDES)):
        return None
    arms = {}
    for side in SIDES:
        a, g = node.sessions[side], node.grippers[side]
        if (node.arm_timing.get(side, {}).get("phase") != "complete"
                or not unchanged(a,g, fixed=before_hold and fixed_finger(node, side))):
            return None
        for mid in range(1, 8):
            report = node.status_readers[side].latest(mid)
            if (not report or report["motor_id"] != mid or report["mode"] != 2 or report["flags"] != 0
                    or (received_after is not None and report["received"] <= received_after)
                    or not 0 <= time.time() - report["received"] < .1):
                return None
        arms[side] = dict(target=list(a.ack_target), feedforward=list(a.ack_feedforward),
                          gripper=g.ack_target, measured=list(node.raw[side]),
                          gains=list(map(list, a.gains)), open_travel_rad=g.max_open,
                          zero_native=node.readers[side].gripper_zero_native)
    return arms


def checkpoint(node, fault, side):
    """Copy a known stationary HOLD from the owner, never from a diagnostic record.

    Require a previously acknowledged tick and unchanged commands at the failed
    tick. An interrupted move or a partial change is not a handoff.
    """
    previous = node.link.last_hold
    at = time.monotonic()
    if not node.hold_requested:
        # note_fault verified the immediately preceding stationary ACK against
        # this failed tick before hold() changes the planning state. A timeout
        # can itself consume the feedback deadline. Use the tick start time.
        link = node.link
        if (not link.last_idle or not link.anchor or link.anchor['capture']
                or link.live_read_gap or not link.missing_ack or link.missing_ack[0] != side
                or link.incomplete_frame != node.frames or link.anchor is not link.last_idle[3]):
            return None
        frame, stamp, owner, snapshot = link.last_idle
        if frame + 1 != node.frames or snapshot['requested']:
            return None
        previous = stamp, owner, snapshot['arms']
        at = node.last
    if (not previous or not idle_planning(node) or node.released_sides
            or node.gravity_rearm or node.gravity_waiting or node.planning_cancel_pending):
        return None
    when, identity, arms = previous
    if identity != fingerprint(node) or not 0 <= at - when <= .1:
        return None
    for s, saved in arms.items():
        a, g = node.sessions[s], node.grippers[s]
        if (not unchanged(a, g) or saved['target'] != a.ack_target or saved['gripper'] != g.ack_target
                or saved['feedforward'] != a.ack_feedforward or saved['gains'] != list(map(list, a.gains))):
            return None
    return dict(fault=fault, first=node.first_fault_timing[side]['timestamp'],
                adapter_serials=dict(ADAPTER_SERIALS), gravity=node.gravity_enabled,
                arms=arms, gripper_config=vars(node.gripper_control).copy())


def matched_handoff(node, running):
    """Stage the normal explicit planning handoff only for matching full banks."""
    packet = node.link.pending
    if (not isinstance(packet,dict) or node.released_sides or node.resume_targets or node.sessions or node.grippers
            or not node.mode_observer_available() or not complete_positions(node.raw)
            or any(count not in (0, 7) for count in running.values())):
        return None
    try:
        if (packet['adapter_serials'] != ADAPTER_SERIALS or packet['fault'] != node.fault
                or packet['first'] != node.first_fault_timing[node.fault.split(':')[0]]['timestamp']
                or node.gravity_enabled is not packet['gravity']
                or packet['gripper_config'] != vars(node.gripper_control)
                or set(packet['arms']) != set(SIDES)):
            return None
        targets = {}
        for s, count in running.items():
            if count == 0:
                continue
            q, ack = node.raw[s], packet['arms'][s]
            if (ack['gains'] != [list(g) for g in ((GAINS[0][0],10.),(GAINS[1][0],15.),*GAINS[2:])]
                    or ack['zero_native'] != node.readers[s].gripper_zero_native
                    or ack['open_travel_rad'] != open_position(s) or len(ack['measured']) != 7):
                return None
            arm = dict(target=ack['target'], measured=ack['measured'][:6],
                       feedforward=HoldSession.validate_support(ack['feedforward']))
            gripper = dict(target=[ack['gripper']], measured=ack['measured'][6:],
                           zero_native=ack['zero_native'],open_travel_rad=ack['open_travel_rad'])
            resume_target(arm, q[:6])
            resume_target(gripper, q[6:])
            targets[s] = dict(arm=arm,gripper=gripper)
        return targets
    except (KeyError, TypeError, ValueError, RuntimeError, OverflowError, AttributeError):
        return None


def fixed_finger(node, side):
    # A completed planning task may keep publishing the same finger setpoint.
    g = node.grippers[side]
    return (getattr(node, 'planning_gripper_targets', {}).get(side) == g.ack_target
            and g.ack_target is not None and abs(node.raw[side][6] - g.ack_target) <= .01)


def unchanged(a, g, *, fixed=False):
    return (len(a.touched) == 6 and g.touched and not a.isolated and not g.isolated
            and not getattr(g, 'measured_start_pending_ack', False)
            and not a.hold_pending and (not g.tracking or fixed) and a.ack_target is not None
            and g.ack_target is not None and a.target == a.ack_target and g.target == g.ack_target
            and a.feedforward == a.ack_feedforward and a.ack_velocity == [0.] * 6
            and a.velocity_target == [0.] * 6 and len(a.ack_target) == 6 and len(a.ack_feedforward) == 6
            and all(math.isfinite(v) for v in (*a.ack_target, *a.ack_feedforward, g.ack_target))
            and a.sent_control == [(a.target[i], 0., *a.gains[i], a.feedforward[i]) for i in range(6)])


class LinkRecovery:
    """Serialized by the motor owner. No task playback, arming or motor reset."""
    def __init__(self):
        self.state = {}
        self.history = None
        self.blocked = False
        self.live = None
        self.last = None
        self.streak = 0
        self.retry_at = 0.
        self.failures = 0
        self.rebinds = 0
        self.pending = self.last_hold = None
        self.missing_ack = None
        self.live_read_gap = False
        self.followup_ack = self.ack_after = None
        self.legacy_gap = False
        self.reader_restart = None
        self.reported_fault = None
        self.previous_blocked = False
        self.idle_owner = None
        self.last_idle = self.anchor = None
        self.incomplete_frame = None

    def remember(self,node):
        # Planning can be idle with hold_requested=False. Keep only the last
        # complete ACK in RAM. Only checkpoint() can qualify a frozen bank.
        self.last_hold = self.last_idle = self.anchor = None
        if not node.manual_enable or not node.preserve_planning_support:
            return
        try:
            if not node.gravity_ready() or node.planning_cancel_pending:
                return
            arms = _acknowledged_arms(node, before_hold=not node.hold_requested)
            if arms:
                when, identity = time.monotonic(), fingerprint(node)
                if node.hold_requested:
                    self.last_hold = (when, identity, arms)
                # The standard stop transition captures the measured finger
                # opening exactly once when tracking a fixed planning request.
                capture = {s for s in SIDES if node.grippers[s].tracking}
                self.last_idle = (node.frames, when, identity, dict(arms=arms, requested=node.hold_requested,
                    capture=capture,
                    gravity=node.gravity_enabled, gripper_config=vars(node.gripper_control).copy()))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
            pass

    def _from_idle(self, node, side, exc):
        """Identify a transport gap between stationary ticks of the same owner."""
        if not self.last_idle or side not in SIDES or not idle_planning(node):
            return False
        frame, when, identity, anchor = self.last_idle
        # A scheduler stall can age out the whole position batch. For a typed
        # read timeout use the last idle ACK only to compare unchanged targets.
        # Recovery still needs three new complete ticks in the same sessions.
        position = str(exc) == POSITION_TIMEOUT
        if (frame + 1 != node.frames or identity != fingerprint(node)
                or node.hold_requested != anchor["requested"]
                or not 0 <= node.last - when or (not position and node.last - when > .1)
                or hasattr(exc, 'concurrent_velocity_failure')):
            return False
        if not position and (node.hold_requested or type(exc) is not StatusTimeout
                or exc.observed_modes or not _MISSING.fullmatch(str(exc))
                or f" on {node.channels[side]}:" not in str(exc)
                or node.arm_timing[side]['phase'] != 'arm_control'):
            return False
        self.anchor, self.live = anchor, identity
        if not self._same_hold(node, missing=side if position else None, entering=True):
            return False
        if position and not self._verified_position_gap(node, side, exc):
            return False
        return True

    def retain(self,node,side):
        self.pending = None
        if not self.blocked:
            try:
                self.pending = checkpoint(node,node.fault,side)
            except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
                pass
        self.last_hold = None
        self.last_idle = None
        if self.missing_ack and not self.anchor:
            try:
                if not self._same_hold(node):
                    self.missing_ack = None
            except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
                self.missing_ack = None

    def _same_hold(self, node, missing=None, *, entering=False):
        """Use the pre-fault HOLD only as a comparison, never a command."""
        packet = self.anchor or self.pending
        if (not packet or set(node.readers) != set(SIDES) or set(node.status_readers) != set(SIDES)
                or self.live != fingerprint(node) or not idle_planning(node)
                or (not entering and not node.hold_requested) or node.released_sides or node.planning_cancel_pending
                or node.gravity_waiting or node.gravity_rearm
                or packet['gravity'] is not node.gravity_enabled
                or packet['gripper_config'] != vars(node.gripper_control)
                or set(packet['arms']) != set(SIDES)
                or set(node.raw) != set(SIDES) - {missing}):
            return False
        for side, saved in packet['arms'].items():
            arm, gripper = node.sessions[side], node.grippers[side]
            fixed = (self.anchor is not None and gripper.tracking and
                     getattr(node, 'planning_gripper_targets', {}).get(side) == saved['gripper'])
            if (self.anchor and not entering and side != missing and not gripper.tracking
                    and side in packet['capture']):
                # Require an ACK for the normal measured-pose capture. Never
                # restore the old opening, or accept a later change in target.
                if (gripper.ack_target != node.raw[side][6]
                        or abs(gripper.ack_target - saved['gripper']) > .01):
                    return False
                packet['capture'].remove(side)
                saved['gripper'] = gripper.ack_target
            if (entering and missing and side != missing and node.gravity_enabled
                    and node.arm_timing[side]['phase'] == 'complete'
                    and getattr(arm, 'gravity_transition', None) == (
                        node.frames-1, tuple(saved['feedforward']), tuple(arm.ack_feedforward))):
                # The other arm completed a normal tick before the failed
                # read returned. Keep that tick's actual ACK as the frozen
                # comparison, only if the gravity calculation links both
                # exact values. No tolerance, command or restart handoff.
                saved['feedforward'] = list(arm.ack_feedforward)
            if (not unchanged(arm, gripper, fixed=fixed) or arm.ack_target != saved['target']
                    or gripper.ack_target != saved['gripper'] or arm.ack_feedforward != saved['feedforward']
                    or gripper.max_open != saved['open_travel_rad']
                    or node.readers[side].gripper_zero_native != saved['zero_native']
                    or list(map(list, arm.gains)) != saved['gains']):
                return False
            if side != missing:
                q = node.raw[side]
                if len(q) != 7 or not all(math.isfinite(x) and abs(x-y) <= .01
                                           for x,y in zip(q, saved['measured'])):
                    return False
        return True

    def _same_motor_read_gap(self, node, side, exc):
        if (self.blocked or not self.missing_ack or str(exc) != POSITION_TIMEOUT
                or not self.live or not self.eligible(node)):
            return False
        original_side, mid, frame = self.missing_ack
        return (side == original_side and node.frames == frame + 1
                and getattr(exc, 'position_timeout_id', None) == mid
                and self._same_hold(node, missing=side)
                and self._verified_position_gap(node, side, exc))

    def _verified_position_gap(self, node, side, exc):
        missing = getattr(exc, 'position_timeout_ids', None)
        if not (missing and missing <= set(range(1, 8)) and node.feedback_errors == {side: POSITION_TIMEOUT}
                and node.arm_timing[side]['phase'] == 'position_read'
                and type(exc) is getattr(node.readers[side], '_call_error', None)):
            return False
        peers = exc.position_timeout_peers
        previous = (self.anchor or self.pending)['arms'][side]['measured'][:6]
        # Motor 7 is a native encoder here, not the converted gripper opening.
        native = getattr(node.readers[side], 'native_gripper_position', None)
        if native is None or set(peers) != set(range(1, 8)) - missing:
            return False
        references = previous + [native]
        return all(abs(value - references[i-1]) <= .01 for i, value in peers.items())

    def _ack_gap_during_hold(self, node, side, exc):
        """A new incomplete batch can interrupt a retained reader's proof.

        This is not the original read: identify the missing joint against
        its own command batch, not the position transaction on an earlier tick.
        Never use this branch to reconstruct a lost session or clear a fault
        for which there was no pre-gap stationary reference.
        """
        if (not self.live_read_gap or not self.live or not self.eligible(node)
                or side != node.fault.partition(":")[0] or node.frames <= self.incomplete_frame
                or type(exc) is not StatusTimeout or exc.observed_modes
                or hasattr(exc, 'concurrent_velocity_failure') or node.feedback_errors
                or node.off_unconfirmed or self.reported_fault
                or node.arm_timing[side].get('phase') != 'arm_control'):
            return False
        single = _SINGLE_ARM.fullmatch(str(exc))
        if not single or single[2] != node.channels.get(side):
            return False
        mid, channel = single.groups()
        details = exc.ack_diagnostics
        ids = {str(i) for i in range(1, 7)}
        if (details.get('channel',channel) != channel or details.get('expected_mode',2) != 2
                or details.get('missing_motor_ids',[int(mid)]) != [int(mid)]
                or ('send_started_at' in details and set(details['send_started_at']) != ids)
                or ('accepted_at' in details and set(details['accepted_at']) != ids - {mid})
                or any(details.get('rejection_counts',{}).get(key)
                       for key in ('wrong_mode','invalid_status'))):
            return False
        return self._same_hold(node)

    def _compatibility_gap(self, node, side, exc):
        """Retain the port's older reader events without overriding typed faults."""
        message = str(exc)
        if (side not in SIDES or self.blocked or not feedback_gap(message)
                or hasattr(exc, 'position_read_failures') or hasattr(exc, 'concurrent_velocity_failure')):
            return False
        if node.fault:
            return self.legacy_gap and self.live is not None
        # Typed position reads use exact ID and peer data in _from_idle.
        # Legacy readers instead report TimeoutError, or a stale sample.
        # An arm lease switching out of HOLD may still need to observe STOP.
        supported = (type(exc) is TimeoutError and _READ_TIMEOUT.fullmatch(message)
                     or type(exc) is RuntimeError and _STALE_SAMPLE.fullmatch(message)
                     or type(exc) is StatusTimeout and not exc.observed_modes
                     and self.last_hold and not node.hold_requested and any(node.lease.allowed.values()))
        return bool(supported and node.manual_enable and node.preserve_planning_support
                    and node.args.drive and not getattr(node.args, "command", None)
                    and not node.released_sides and not node.exit_requested
                    and not node.teaching_busy() and not node.recovery_busy()
                    and not node.recovery.incident and not node.local_trajectory
                    and set(node.sessions) == set(node.grippers) == set(SIDES))

    def note_fault(self, node, side, exc):
        message = str(exc)
        self.invalidate()
        self.reader_restart = None
        if not node.fault:
            self.idle_owner = (fingerprint(node) if side in SIDES and idle_planning(node)
                               and set(node.sessions) == set(node.grippers) == set(SIDES)
                               and not node.released_sides and not node.planning_cancel_pending else None)
            self.blocked = False
            self.live = None
            self.state = {}
            self.anchor = self.incomplete_frame = None
            self.missing_ack = None
            self.live_read_gap = self.legacy_gap = False
            self.followup_ack = self.ack_after = None
        if self._compatibility_gap(node, side, exc):
            if not node.fault:
                self.live = fingerprint(node)
                self.legacy_gap = True
            self.incomplete_frame = node.frames
            self.state = dict(phase="waiting_feedback", restored=False)
            return
        if not node.fault:
            # Observe idle state before the owner calls hold(). No recovered
            # sample can count until the actual HOLD has subsequently taken.
            try:
                idle = self._from_idle(node, side, exc)
            except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
                idle = False
            if not idle:
                self.live = self.anchor = None
            else:
                self.incomplete_frame = node.frames
            if idle and message == POSITION_TIMEOUT:
                self.live_read_gap = True
                self.state = dict(phase="waiting_feedback", restored=False)
                return
            # Preserve the existing explicit HOLD path.
            if (_MISSING.fullmatch(message) and idle_planning(node)
                    and node.hold_requested and not node.released_sides
                    and set(node.sessions) == set(node.grippers) == set(SIDES)):
                self.live = fingerprint(node)
            single = _SINGLE_ARM.fullmatch(message)
            if (self.live and single and type(exc) is StatusTimeout and not exc.observed_modes
                    and single[2] == node.channels.get(side)
                    and node.arm_timing.get(side, {}).get('phase') == 'arm_control'):
                self.missing_ack = (side, int(single[1]), node.frames)
        else:
            try:
                if self._ack_gap_during_hold(node, side, exc):
                    # note_fault already discarded earlier samples. Require
                    # every joint to answer anew after this incomplete batch.
                    self.followup_ack, self.ack_after = message, time.time()
                    self.incomplete_frame = node.frames
                    self.state = dict(phase="waiting_feedback", restored=False)
                    return
                if not self.live_read_gap and self._same_motor_read_gap(node, side, exc):
                    # This tick has NO position proof. Only later full HOLD ticks count.
                    self.live_read_gap = True
                    self.incomplete_frame = node.frames
                    self.state = dict(phase="waiting_feedback", restored=False)
                    return
            except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
                pass  # A malformed observation must not interrupt fault persistence.
            self.missing_ack = None
        if (side not in SIDES or not link_error(message) or self.live_read_gap
                or hasattr(exc, 'concurrent_velocity_failure')):
            self.blocked = True
            self.pending = None
            self.state = {}
        if not _MISSING.fullmatch(message) or self.blocked:
            self.live = None
        if not self.blocked:
            self.state = dict(phase="waiting_feedback", restored=False)

    def retry_held_feedback(self, node):
        """Explicit reset after a transport interruption outlasted the idle snapshot."""
        if (self.idle_owner is None or self.idle_owner != fingerprint(node)
                or self.reported_fault or node.off_unconfirmed or node.planning_cancel_pending
                or not retained_feedback_gap(node.fault, node.first_fault_timing, node.side_errors)):
            return False
        if self.live and self.eligible(node):
            return True  # Repeated button presses must not restart confirmation.
        node.refresh_link_gravity()
        arms = confirmed_hold(node)
        if not arms:
            return False
        # This is a comparison only. No re-enable, new setpoint or restoration
        # of a trajectory. Require three subsequent complete stationary ticks.
        self.invalidate()
        self.live = self.idle_owner
        self.anchor = dict(arms=arms, capture=set(), gravity=node.gravity_enabled,
                           gripper_config=vars(node.gripper_control).copy())
        self.incomplete_frame = node.frames
        self.ack_after = time.time()
        self.pending = self.missing_ack = self.followup_ack = None
        self.blocked = self.live_read_gap = False
        self.legacy_gap = True
        self.state = dict(phase="confirming_hold", restored=False, samples=0)
        return True

    def motor_fault(self,node,side,stamp):
        if not node.fault or self.blocked:
            return
        self.pending = self.live = None
        self.blocked = True
        self.state = dict(phase="motor_fault", restored=False, side=side, sampled_at=stamp)
        self.reported_fault = dict(self.state)
        self.invalidate()
        node.save_control_state()

    def invalidate(self):
        self.last = None
        self.streak = 0

    def eligible(self, node):
        if self.reader_restart is not None:
            return (not self.blocked and self.reader_restart == node.fault
                    and not node.sessions and not node.grippers and not node.off_unconfirmed
                    and (not node.released_sides or awaiting_handoff(node))
                    and node.hold_requested and idle_planning(node)
                    and not self.reported_fault
                    and (awaiting_handoff(node)
                         or retained_feedback_gap(node.fault, node.first_fault_timing, node.side_errors, new_reader=True)))
        accepts = feedback_gap if self.legacy_gap and self.live else link_error
        if self.live_read_gap:
            latest = self.followup_ack or POSITION_TIMEOUT
            if (not self.live or node.side_errors != {node.fault.partition(":")[0]: latest}
                    or node.off_unconfirmed or self.reported_fault):
                return False
            accepts = lambda error: error == POSITION_TIMEOUT or bool(_MISSING.fullmatch(error or ''))
        return (not self.blocked and link_incident(node.fault, node.first_fault_timing, node.side_errors,
                                                   accepts=accepts)
                and idle_planning(node) and node.hold_requested)

    def _reject_read_gap(self):
        self.blocked = True
        self.pending = self.live = self.anchor = None
        self.state = dict(phase="unverified_hold", restored=False)
        self.invalidate()

    def retry(self, detail):
        if self.live_read_gap and self.live:
            # An exception interrupted proof. A later good frame cannot erase it.
            self._reject_read_gap()
            return
        self.invalidate()
        self.failures += 1
        self.retry_at = time.monotonic() + min(2 ** min(self.failures - 1, 4), 15)
        self.state = dict(phase="waiting_feedback", restored=False,
                          retries=self.failures, detail=str(detail)[:200])

    def observe(self, node, sample):
        """Reconcile an inhibited reader. A RUN motor never proves an attached HOLD."""
        if not self.eligible(node) or not node.mode_observer_available() or node.feedback_errors:
            self.invalidate()
            return
        now = time.time()
        start, end = sample["started"], sample["sampled_at"]
        if (not (0 < start <= end <= now and now - start <= 2.)
                or sample["pid"] != os.getpid() or sample["adapter_serials"] != ADAPTER_SERIALS or not complete_positions(node.raw)
                or set(sample["arms"]) != set(SIDES)):
            raise ValueError("Incomplete or expired mode sample")
        modes = {}
        for s in SIDES:
            rows = sample["arms"][s]
            if ([r["id"] for r in rows] != list(range(1, 8)) or
                    any(r["mode"] not in (0, 2) or not start <= r["at"] <= end for r in rows)):
                raise ValueError("Incomplete or stale motor bank")
            if any(r["flags"] for r in rows):
                self.motor_fault(node,s,end)
                return
            modes[s] = tuple(r["mode"] for r in rows)
        self.failures = 0
        running = {s: modes[s].count(2) for s in SIDES}
        measured = getattr(node.args,'measured_start',False)
        targets = matched_handoff(node, running) if not measured and any(running.values()) else None
        now_key = (fingerprint(node), modes, node.fault, targets)
        if (not self.last or self.last[0] != now_key or not 0 < start - self.last[1] <= 20.
                or node.frames <= self.last[2]):
            self.streak = 0
        self.last = (now_key, end, node.frames)
        self.streak += 1
        self.state = dict(phase="confirming", restored=False, sampled_at=end,
                          running=running, samples=self.streak, rebinds=self.rebinds)
        if self.streak < 2:
            return
        if any(running.values()):
            if measured and all(count in (0,7) for count in running.values()):
                # Observation only. The explicit ON service reads the pose again.
                node.retire_link_fault("measured_ready", released=True)
                return
            if targets:
                node.retire_link_fault("handoff_prepared", released=True, targets=targets)
                return
            self.state.update(phase="handoff_required", restored=True,
                              unattached=[s for s in SIDES if running[s]])
            if self.reader_restart and not self.pending and not awaiting_handoff(node):
                if not node.retire_communication_timeout():
                    return
                # Same banks and reader, only the fault label changed during commit.
                self.last = ((now_key[0], modes, node.fault, targets), end, node.frames)
            self.retry_at = time.monotonic() + 10.
            return
        node.retire_link_fault("stopped", released=True)

    def tick(self, node):
        # No I/O here. Only called on a retained transport incident, after
        # both joins; a failed joint or command cannot contribute partial proof.
        if self.live is None or not node.fault:
            return
        if node.frames == self.incomplete_frame:
            return  # An incomplete tick never counts as proof.
        if (self.legacy_gap and fingerprint(node) == self.live and node.hold_requested
                and not self.blocked and not node.released_sides and not node.exit_requested
                and not node.recovery.incident and not self.eligible(node)):
            # Wait for the preexisting planning lease to acknowledge STOP.
            self.invalidate()
            self.state = dict(phase="waiting_feedback", restored=False)
            return
        if fingerprint(node) != self.live or not self.eligible(node):
            if self.live_read_gap:
                self._reject_read_gap()
                return
            self.live = None
            self.invalidate()
            return
        arms = _acknowledged_arms(node, received_after=self.ack_after)
        if self.followup_ack:
            self.ack_after = time.time()
        if (self.live_read_gap or self.anchor) and (not arms or not self._same_hold(node)):
            self._reject_read_gap()
            return
        # The 100 ms read timeout can age out the last gravity response. A
        # stale response never counts, even with 14 otherwise valid reports.
        if not arms or not node.gravity_ready():
            self.state = dict(phase="waiting_feedback", restored=False)
            self.invalidate()
            return
        now = time.monotonic()
        if (not self.last or self.last[2] + 1 != node.frames or not 0 < now - self.last[1] <= .1
                or any(arms[s]["target"] != self.last[0][s]["target"]
                       or arms[s]["feedforward"] != self.last[0][s]["feedforward"]
                       or arms[s]["gripper"] != self.last[0][s]["gripper"]
                       or any(abs(x-y) > .01 for x, y in zip(arms[s]["measured"], self.last[0][s]["measured"]))
                       for s in SIDES)):
            self.streak = 0
        self.last = (self.last[0] if self.streak else arms, now, node.frames)
        self.streak += 1
        self.state = dict(phase="confirming_hold", restored=False, samples=self.streak)
        if self.streak >= 3:
            node.retire_link_fault("hold_restored", released=False)

    def receipt(self, node, phase):
        return dict(phase=phase, restored=True, recovered_at=time.time(),
                    fault=node.fault, first_fault_timing=deepcopy(node.first_fault_timing),
                    side_errors=dict(node.side_errors), samples=self.streak,
                    rebinds=self.rebinds)
