"""In-memory simulated CAN frames only. No interfaces are opened."""
import errno
import json
import socket
import struct

import pytest

from rebot_vr_mock import rs_status
from rebot_vr_mock.hardware_hold import HoldSession, MotorFault
from rebot_vr_mock.rs_status import RSStatus, SO_RXQ_OVFL, StatusTimeout
from test_hardware_hold import Reader
from test_rs_status import packet


class Bus:
    def __init__(self, supported=True):
        self.supported = supported
        self.frames = []
        self.reads = 0
        self.timeout = None

    def setsockopt(self, level, option, value):
        if (level, option) == (socket.SOL_SOCKET, SO_RXQ_OVFL) and not self.supported:
            raise OSError(errno.ENOPROTOOPT, 'unsupported')

    def bind(self, channel): pass
    def settimeout(self, value): self.timeout = value
    def gettimeout(self): return self.timeout

    def recvmsg(self, size, ancillary_size):
        self.reads += 1
        if self.frames:
            return self.frames.pop(0)
        raise TimeoutError()


def frame(mid, at=10.01, *, mode=2, flags=0, drops=None):
    data, anc, _, _ = packet(at, motor=mid, mode=mode, fault=flags)
    if drops is not None:
        anc.append((socket.SOL_SOCKET, SO_RXQ_OVFL, struct.pack('=I', drops)))
    return data, anc, 0, None


def receiver(monkeypatch, supported=True):
    bus = Bus(supported)
    monkeypatch.setattr(socket, 'socket', lambda *a: bus)
    monkeypatch.setattr(rs_status.time, 'time', lambda: 10.03)
    return RSStatus('can1'), bus


def test_timeout_diagnostics_preserve_kernel_stamps_modes_and_single_receive(monkeypatch):
    status, bus = receiver(monkeypatch)
    bus.frames = [frame(2, drops=8), frame(1)]
    assert status([1, 2], 10., 2) == {2: 2, 1: 2}
    bus.frames = [frame(3, 9.99), frame(2, drops=11), frame(2), frame(7),
                  (frame(3)[0], [], 0, None), (b'invalid', [], 0, None),
                  frame(3, 10.04), frame(3, mode=0)]
    with pytest.raises(StatusTimeout) as failure:
        status([2, 3], 10., 2, timeout_s=.02)
    assert str(failure.value) == 'Motor 3 on can1: no fresh mode 2 status, received modes {3: 0}'
    assert failure.value.observed_modes == {3: 0}
    info = json.loads(json.dumps(failure.value.ack_diagnostics, allow_nan=False))
    assert info['accepted_at'] == {'2': 10.01}
    assert info['last_rejected']['3'] == dict(reason='wrong_mode', received_at=10.01, mode=0)
    assert info['rejection_counts'] == dict(before_batch=1, duplicate=1, unrequested=1,
        missing_kernel_timestamp=1, invalid_size=1, future_timestamp=1, wrong_mode=1)
    assert info['rxq_overflow_enabled'] and info['rxq_drops_total'] == 11 and info['rxq_drops_delta'] == 3
    assert info['wait_timeout_ms'] == 20 and bus.timeout == .08 and bus.reads == 11


@pytest.mark.parametrize('supported', [True, False])
def test_no_counter_is_not_a_zero_drop_measurement(monkeypatch, supported):
    status, bus = receiver(monkeypatch, supported)
    bus.frames = [frame(3, 9.90)]
    with pytest.raises(StatusTimeout) as failure:
        status([3], 9.8, 2)
    assert str(failure.value) == 'Motor 3 on can1: no fresh mode 2 status'
    info = failure.value.ack_diagnostics
    assert info['rejection_counts'] == {'stale_timestamp': 1}
    assert info['rxq_overflow_enabled'] is supported
    assert info['rxq_drops_total'] is None and info['rxq_drops_delta'] is None
    assert bus.reads == 2


def test_counter_wrap_no_stale_sample_and_motor_fault_preserved(monkeypatch):
    status, bus = receiver(monkeypatch)
    for value, delta in [(0xffffffff, None), (1, 2), (None, None)]:
        bus.frames = [frame(1, drops=value)]
        with pytest.raises(StatusTimeout) as failure:
            status([1, 3], 10., 2)
        info = failure.value.ack_diagnostics
        assert info['rxq_drops_total'] == value and info['rxq_drops_delta'] == delta
    bus.frames = [frame(3, flags=16)]
    with pytest.raises(MotorFault) as failure:
        status([3], 10., 2)
    assert failure.value.flags == 16 and bus.timeout == .08


def test_arm_timeout_records_submission_times_without_extra_commands(monkeypatch):
    status, bus = receiver(monkeypatch)
    clock = iter(10. + i*.0001 for i in range(30))
    monkeypatch.setattr(rs_status.time, 'time', lambda: next(clock))
    bus.frames = [frame(mid, 10.0007) for mid in [6, 1, 4, 2, 5]]
    reader = Reader()
    session = HoldSession(reader, status)
    session.touched = reader.motors[:6]
    session.target = reader.q[:6]
    with pytest.raises(StatusTimeout) as failure:
        session.tick(.01)
    info = failure.value.ack_diagnostics
    assert info['channel'] == 'can1' and info['missing_motor_ids'] == [3]
    assert info['batch_started_at'] == 10. and info['wait_timeout_ms'] == 80
    assert info['send_started_at'] == {str(i): 10.+i*.0001 for i in range(1, 7)}
    assert list(info['accepted_at']) == ['6', '1', '4', '2', '5']
    assert bus.reads == 6 and not reader.motors[6].calls
    for i, motor in enumerate(reader.motors[:6]):
        assert motor.calls == [('mit', (reader.q[i], 0., *session.gains[i], 0.))]
    assert session.ack_target is None
