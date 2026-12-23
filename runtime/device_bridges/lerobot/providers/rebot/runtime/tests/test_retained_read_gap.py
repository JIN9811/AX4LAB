"""Mock controller only. No CAN, SDK, camera or hardware endpoints."""
from copy import deepcopy
import json

import pytest

from rebot_vr_mock.hardware_hold import MotorFault
from rebot_vr_mock.hardware_observation import POSITION_TIMEOUT
from rebot_vr_mock.link_recovery import LinkRecovery, link_error, link_incident
from rebot_vr_mock.rs_status import StatusTimeout
from test_link_recovery import Replies, make, node, tick, assert_no_release
from test_position_evidence import CallError, failed_read


class Status(Replies):
    failure = None

    def __call__(self, ids, since, mode, **kw):
        if self.failure is not None:
            error, self.failure = self.failure, None
            raise error
        return super().__call__(ids, since, mode, **kw)


def start(node, tmp_path):
    n = make(node, tmp_path)
    n.channels = {'left': 'can1', 'right': 'can0'}
    for side in n.channels:
        n.readers[side]._call_error = CallError
        n.readers[side].native_gripper_position = n.readers[side].q[-1]
        n.status_readers[side] = Status(side)
        n.status_readers[side].mode = 0
    n.start_motors()
    tick(n)
    assert n.link.last_hold
    for r in n.readers.values():
        for motor in r.motors:
            motor.calls.clear()
    return n


def missing(n, side='left', error=None):
    n.status_readers[side].failure = error or StatusTimeout(n.channels[side], {3}, 2, {})
    tick(n)
    assert n.fault and n.hold_requested


def gap(n, side='left', error=None):
    reader = n.readers[side]
    previous = reader.read
    error = error or failed_read({3: CallError(POSITION_TIMEOUT)}, reader.q)
    reader.read = lambda: (_ for _ in ()).throw(error)
    try:
        tick(n)
    finally:
        reader.read = previous
    assert n.fault and n.hold_requested and not n.link.streak


def retained(n):
    return deepcopy({side: (arm.target, arm.feedforward, arm.gains, n.grippers[side].target)
                     for side, arm in n.sessions.items()})


@pytest.mark.parametrize('side', ['left', 'right'])
def test_single_typed_timeout_in_same_idle_session_only(node, tmp_path, side):
    n = start(node, tmp_path)
    original = retained(n)
    missing(n, side)
    gap(n, side)
    state = json.loads((tmp_path/'motor-control-state.json').read_text())
    assert state['link_recovery_blocked'] and 'link_hold_checkpoint' not in state
    assert not link_error(POSITION_TIMEOUT)
    assert not link_incident(state['fault'], state['first_fault_timing'], state['side_errors'])
    assert n.link.live_read_gap and not n.link.blocked
    for count in (1, 2):
        tick(n)
        assert n.fault and n.link.streak == count and retained(n) == original
    tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm and not any(n.tracking.values())
    assert n.link.history['phase'] == 'hold_restored' and n.link.history['samples'] == 3
    first = n.link.history['first_fault_timing'][side]
    assert first['error'].startswith('Motor 3 on ')
    assert first['subsequent'][0]['read_failures'][0]['motor_id'] == 3
    assert retained(n) == original
    # Every submission is the existing per-tick stationary HOLD, never extras.
    for bank, reader in n.readers.items():
        target, ff, gains, _ = original[bank]
        for index, motor in enumerate(reader.motors):
            expected = 5 if bank != side else (4 if index < 6 else 3)
            assert len(motor.calls) == expected
            if index < 6:
                assert set(motor.calls) == {('mit', (target[index], 0., *gains[index], ff[index]))}
            else:
                assert all(op == 'mit' and args[:3] == (0., 0., 0.) and args[-1] == 0.
                           for op, args in motor.calls)
    assert_no_release(n)


def test_gravity_must_return_before_any_of_the_three_samples_count(node, tmp_path):
    n = start(node, tmp_path)
    missing(n)
    n.gravity_ready = lambda: False
    gap(n)
    for _ in range(3):
        tick(n)
        assert n.fault and n.link.streak == 0
    n.gravity_ready = lambda: True
    for _ in range(2):
        tick(n)
        assert n.fault
    tick(n)
    assert n.link.history['phase'] == 'hold_restored' and n.hold_requested
    assert_no_release(n)


def test_only_already_acknowledged_gripper_targets_survive(node, tmp_path):
    n = start(node, tmp_path)
    acknowledged = n.grippers['right'].ack_target
    n.planning_gripper_targets = {'left': n.grippers['left'].ack_target+.2, 'right': acknowledged}
    missing(n)
    gap(n)
    for _ in range(3):
        tick(n)
    assert not n.fault and n.hold_requested
    assert n.planning_gripper_targets == {'right': acknowledged}
    assert_no_release(n)


@pytest.mark.parametrize('cause', [
    'wrong_motor', 'other_arm', 'ambiguous_batch', 'fake_string', 'velocity', 'tracking',
    'other_channel', 'unstaged', 'stale_preceding', 'changed_on_failure', 'mixed_mode',
    'second_timeout', 'gravity', 'lease', 'motor_fault', 'stale', 'wrong_mode', 'flags', 'motion',
    'changed_gain', 'changed_target', 'changed_support', 'gripper', 'session', 'restart',
    'other_joint_moved', 'native_gripper_moved', 'missing_native',
    'malformed_report', 'calibration', 'ambiguous_partial',
])
def test_other_failures_or_changed_support_never_qualify(node, tmp_path, cause):
    n = start(node, tmp_path)
    ack = None
    if cause == 'other_channel': ack = StatusTimeout('can0', {3}, 2, {})
    if cause == 'mixed_mode': ack = StatusTimeout('can1', {3}, 2, {3: 0})
    if cause == 'unstaged': n.hold_requested = False
    if cause == 'stale_preceding': n.link.last_hold = None
    if cause == 'tracking': n.lease.allowed['left'] = True
    if cause == 'changed_on_failure': n.readers['left'].q[1] += .02
    if cause == 'velocity':
        n.readers['left'].motors[6].robstride_get_param_f32_host_id = lambda *a: (_ for _ in ()).throw(RuntimeError('bad velocity'))
    missing(n, error=ack)
    if cause == 'velocity':
        assert n.first_fault_timing['left']['read_failures'][0]['register'] == '0x701B'
        n.readers['left'].motors[6].robstride_get_param_f32_host_id = lambda *a: 0.
    n.lease.allowed['left'] = False
    error = None
    if cause in ('other_joint_moved', 'native_gripper_moved'):
        q = n.readers['left'].q.copy()
        q[-1 if cause == 'native_gripper_moved' else 0] += .02
        error = failed_read({3: CallError(POSITION_TIMEOUT)}, q)
    if cause == 'missing_native': n.readers['left'].native_gripper_position = None
    if cause == 'ambiguous_partial':
        error = failed_read({3: CallError(POSITION_TIMEOUT)}, n.readers['left'].q)
        error.position_timeout_peers[4] = None
    if cause == 'wrong_motor': error = failed_read({2: CallError(POSITION_TIMEOUT)})
    if cause == 'ambiguous_batch': error = failed_read({3: CallError(POSITION_TIMEOUT), 4: ValueError('bad')})
    if cause == 'fake_string': error = RuntimeError(POSITION_TIMEOUT)
    gap(n, side='right' if cause == 'other_arm' else 'left', error=error)
    if cause == 'restart':
        n.link = LinkRecovery()
        n.load_control_state()
        assert n.link.blocked and not n.link.live and not n.link.pending
    if cause == 'second_timeout': gap(n)
    if cause == 'gravity': n.record_fault(RuntimeError('gravity error'), 'right')
    if cause == 'lease': n.lease.allowed['right'] = True
    if cause == 'motor_fault': n.status_readers['right'].failure = MotorFault(2, 16)
    if cause == 'stale': n.status_readers['right'].stale = True
    if cause == 'malformed_report':
        old_latest = n.status_readers['right'].latest
        n.status_readers['right'].latest = lambda mid: {'mode': 2}
    if cause == 'calibration': n.readers['left'].gripper_zero_native += .01
    if cause == 'wrong_mode': n.status_readers['right'].failure = StatusTimeout('can0', {2}, 2, {2: 0})
    if cause == 'flags': n.status_readers['right'].flags = 16
    if cause == 'motion': n.readers['right'].q[0] += .02
    if cause == 'changed_gain': n.sessions['left'].gains = ((50., 4.),) + n.sessions['left'].gains[1:]
    if cause == 'changed_target': n.sessions['left'].target[0] += .02
    if cause == 'changed_support': n.sessions['left'].feedforward[0] += .01
    if cause == 'gripper': n.grippers['right'].target += .02
    if cause == 'session': n.status_readers['right'] = Status('right')
    tick(n)
    if cause == 'malformed_report': n.status_readers['right'].latest = old_latest
    if cause == 'calibration': n.readers['left'].gripper_zero_native -= .01
    if cause == 'motion': n.readers['right'].q[0] -= .02
    n.status_readers['right'].flags = 0
    n.status_readers['right'].stale = False
    n.lease.allowed['right'] = False
    for _ in range(5):
        tick(n)
    assert n.fault and n.hold_requested and not n.link.history
    assert_no_release(n)
