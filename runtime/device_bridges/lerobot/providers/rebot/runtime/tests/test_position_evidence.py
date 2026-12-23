"""Offline position diagnostics. No SDK, ports, or ROS required."""
import json
from types import SimpleNamespace as NS

import pytest

from rebot_vr_mock.hardware_observation import PositionReader, POSITION_TIMEOUT
from test_fault_archive import owner


class CallError(RuntimeError):
    pass


def failed_read(errors, positions=None):
    calls = []

    def motor(mid, host, model):
        def read(register, host, timeout):
            calls.append((mid, register, host, timeout))
            value = errors.get(mid, positions[mid-1] if positions else mid / 10)
            if isinstance(value, Exception):
                raise value
            return value
        return NS(robstride_get_param_f32_host_id=read, close=lambda: None)

    factory = lambda **kw: NS(add_robstride_motor=motor, close_bus=lambda: None, close=lambda: None)
    reader = PositionReader('mock', factory)
    reader._call_error = CallError
    try:
        with pytest.raises(Exception) as caught:
            reader.read()
    finally:
        reader.close()
    assert sorted(calls) == [(i, 0x7019, 0xFD, 100) for i in range(1, 8)]
    return caught.value


def test_position_timeout_keeps_exception_and_motor_identity():
    error = CallError(POSITION_TIMEOUT)
    exc = failed_read({3: error})
    assert exc is error and str(exc) == POSITION_TIMEOUT
    assert exc.position_timeout_id == 3
    assert exc.position_read_failures == [dict(motor_id=3, host_id='0xFD', register='0x7019',
                                                exception='CallError', error=POSITION_TIMEOUT)]


@pytest.mark.parametrize('bad', [CallError(POSITION_TIMEOUT), ValueError('invalid read'), float('nan')])
def test_multiple_failures_and_invalid_values_are_all_reported(bad):
    error = CallError(POSITION_TIMEOUT)
    exc = failed_read({2: error, 5: bad})
    assert exc is error and not exc.position_timeout_id
    assert [row['motor_id'] for row in exc.position_read_failures] == [2, 5]


def test_diagnostic_history_keeps_motor_changes_and_original_fault(owner):
    owner.record_fault(RuntimeError('ACK lost'), 'left')
    for mid in (3, 3, 5):
        owner.record_fault(failed_read({mid: CallError(POSITION_TIMEOUT)}), 'left')
    owner.record_fault(RuntimeError('other error'), 'left')
    state = json.loads(owner.args.state_file.read_text())
    assert state['fault'] == 'left: ACK lost'
    assert state['side_errors'] == {'left': 'other error'}
    row = state['first_fault_timing']['left']
    assert row['error'] == 'ACK lost'
    events = row['subsequent']
    assert [e['error'] for e in events] == [POSITION_TIMEOUT, POSITION_TIMEOUT, 'other error']
    assert [e['read_failures'][0]['motor_id'] for e in events[:2]] == [3, 5]
    owner.load_control_state()
    assert owner.first_fault_timing['left'] == row


def test_diagnostic_history_bounded_and_archive_immutable(owner):
    owner.record_fault(failed_read({6: CallError(POSITION_TIMEOUT)}), 'right')
    for index in range(18):
        owner.record_fault(RuntimeError(str(index)), 'right')
    assert len(owner.pending) == 1
    owner.pending.pop()()
    saved = json.loads(owner.args.state_file.read_text())['first_fault_timing']['right']
    packet, = (owner.args.state_file.parent/'motor-fault-archive').glob('*.json')
    archived = json.loads(packet.read_text())
    assert archived['read_failures'] == saved['read_failures']
    assert archived['read_failures'][0]['motor_id'] == 6
    assert saved['error'] == POSITION_TIMEOUT and saved['omitted_transitions'] == 2
    assert [row['error'] for row in saved['subsequent']] == list(map(str, range(2, 18)))


def test_fault_preserves_rx_diagnostics_and_state_before_hold(owner):
    owner.hold_requested = False
    owner.tracking = {'left': False, 'right': False}
    owner.lease = NS(allowed={'left': False, 'right': False})
    owner.frames = 6103
    err = TimeoutError('missing 3')
    err.ack_diagnostics = {'accepted_at': {'1': 101.12}, 'missing_motor_ids': [3]}
    owner.record_fault(err, 'left')
    owner.hold_requested = True
    owner.lease.allowed['left'] = True
    err.ack_diagnostics['accepted_at'].clear()
    owner.pending.pop()()
    saved = json.loads(owner.args.state_file.read_text())['first_fault_timing']['left']
    packet, = (owner.args.state_file.parent/'motor-fault-archive').glob('*.json')
    archived = json.loads(packet.read_text())
    assert archived['ack_diagnostics'] == saved['ack_diagnostics']
    assert archived['ack_diagnostics']['accepted_at'] == {'1': 101.12}
    assert archived['at_fault']['hold_requested'] is False
    assert archived['at_fault']['allowed']['left'] is False
    assert archived['at_fault']['frame'] == 6103
