import socket
import struct
import errno
import pytest
from rebot_vr_mock.rs_status import RSStatus, StatusTimeout


def fake_receiver(receive):
    from types import SimpleNamespace
    status = object.__new__(RSStatus)
    status.channel = 'can1'
    status.bus = SimpleNamespace(recvmsg=receive, gettimeout=lambda: .08, settimeout=lambda _: None)
    return status


def packet(received, *, mode=0, fault=16, motor=2, temperature=35.):
    cid = (2 << 24) | (mode << 22) | (fault << 16) | (motor << 8) | 0xfd
    ns = round(received*1e9)
    payload = b'\0'*6 + round(temperature*10).to_bytes(2, 'big')
    return (struct.pack('=IB3x8s', cid, 8, payload),
        [(socket.SOL_SOCKET, 35, struct.pack('=qq', ns//10**9, ns%10**9))], 0, None)


def test_nonblocking_drain_retains_fresh_type2_telemetry_without_sdk_cache(monkeypatch):
    import rebot_vr_mock.rs_status as module
    class Bus:
        timeout = .08
        pending = [packet(9.), packet(10.02), packet(9.9, fault=0)]
        def gettimeout(self): return self.timeout
        def setblocking(self, flag): self.timeout = None if flag else 0.
        def settimeout(self, value): self.timeout = value
        def recvmsg(self, *args):
            assert self.timeout == 0., 'Recovery drain must not block healthy control'
            if not self.pending: raise BlockingIOError()
            return self.pending.pop(0)
    monkeypatch.setattr(module.time, 'time', lambda: 10.03)
    status = object.__new__(RSStatus); status.bus = Bus()
    assert callable(getattr(status, 'drain', None)), 'Fresh recovery telemetry drain missing'
    status.drain()
    assert status.latest(2) == dict(motor_id=2, mode=0, flags=16, temperature=35., received=10.02)
    assert status.bus.timeout == .08
    monkeypatch.setattr(module.time, 'time', lambda: 10.2)
    assert status.latest(2) is None


def test_fault_report_consumed_by_regular_hold_ack_is_available_for_recovery(monkeypatch):
    import rebot_vr_mock.rs_status as module
    from rebot_vr_mock.hardware_hold import MotorFault
    monkeypatch.setattr(module.time, 'time', lambda: 10.03)
    status = fake_receiver(lambda *args: packet(10.02))
    with pytest.raises(MotorFault): status([2], 10., 2)
    assert callable(getattr(status, 'latest', None)), 'Fault telemetry is discarded'
    assert status.latest(2)['temperature'] == 35.


def test_kernel_filter_keeps_fault_and_mode_status_but_excludes_parameter_flood(monkeypatch):
    options = {}
    class Bus:
        def setsockopt(self, level, name, value): options[level, name] = value
        def bind(self, address): pass
        def settimeout(self, timeout): pass
    monkeypatch.setattr(socket, 'socket', lambda *args: Bus())
    RSStatus('unused')
    filters = options.get((socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER))
    assert filters is not None, 'Unfiltered parameter replies fill the idle status socket'
    cid, mask = struct.unpack('=II', filters)
    accepts = lambda value: value & mask == cid & mask
    for mode in (0, 2):
        for fault in (0, 2, 16, 63):
            assert accepts(socket.CAN_EFF_FLAG | (2 << 24) | (mode << 22) | (fault << 16) | (7 << 8) | 0xfd)
    assert not accepts(socket.CAN_EFF_FLAG | (17 << 24) | (7 << 8) | 0xfd)
    assert not accepts(socket.CAN_EFF_FLAG | (2 << 24) | (7 << 8) | 0xfe)
    assert not accepts(0x2fd)


def test_mode_query_ignores_old_frames_and_returns_current_run_state(monkeypatch):
    import rebot_vr_mock.rs_status as module
    packets=[]
    for received,mode in ((9.,0),(10.02,2)):
        cid=(2<<24)|(mode<<22)|(1<<8)|0xfd
        ns=round(received*1e9)
        packets.append((struct.pack('=IB3x8s',cid,8,b'\0'*8),
            [(socket.SOL_SOCKET,35,struct.pack('=qq',ns//10**9,ns%10**9))],0,None))
    monkeypatch.setattr(module.time,'time',lambda:10.03)
    s = fake_receiver(lambda *a: packets.pop(0))
    assert s([1],10.,None)=={1:2}


def status_after_link_error(monkeypatch, *, up=True, second_error=None):
    import rebot_vr_mock.rs_status as module
    replies = [OSError(errno.ENETDOWN, 'Network is down')]
    # A recovered socket must still ignore feedback from before the command.
    for received in (9., 10.02):
        ns = round(received * 1e9)
        replies.append((struct.pack('=IB3x8s', (2 << 24) | (1 << 8) | 0xfd, 8, b'\0'*8),
            [(socket.SOL_SOCKET, 35, struct.pack('=qq', ns//10**9, ns%10**9))], 0, None))
    if second_error is not None: replies[1] = second_error
    def recvmsg(*args):
        reply = replies.pop(0)
        if isinstance(reply, Exception): raise reply
        return reply
    monkeypatch.setattr(module.time, 'time', lambda: 10.03)
    s = fake_receiver(recvmsg)
    monkeypatch.setattr(s, '_link_is_up', lambda: up, raising=False)
    return s


def test_recovered_can_link_consumes_old_down_error_but_requires_fresh_status(monkeypatch):
    s = status_after_link_error(monkeypatch)
    assert s([1], 10., 0) == {1: 0}


def test_currently_down_link_still_fails(monkeypatch):
    s = status_after_link_error(monkeypatch, up=False)
    with pytest.raises(OSError) as exc: s([1], 10., 0)
    assert exc.value.errno == errno.ENETDOWN


@pytest.mark.parametrize('error', [OSError(errno.ENETDOWN, 'down again'), OSError(errno.ENODEV, 'removed')])
def test_link_recovery_does_not_hide_repeated_errors(monkeypatch, error):
    s = status_after_link_error(monkeypatch, second_error=error)
    with pytest.raises(type(error)) as exc: s([1], 10., 0)
    assert exc.value is error


def test_link_recovery_does_not_treat_missing_feedback_as_success(monkeypatch):
    s = status_after_link_error(monkeypatch, second_error=TimeoutError('no reply'))
    with pytest.raises(StatusTimeout, match='Motor 1 on can1: no fresh mode 0 status'):
        s([1], 10., 0)


@pytest.mark.parametrize('flags,expected', [(0xc1, True), (0xc0, False)])
def test_link_check_reads_flags_of_bound_interface(monkeypatch, flags, expected):
    from types import SimpleNamespace
    import fcntl
    def ioctl(fd, request, data):
        assert fd == 42 and request == 0x8913
        assert data[:16].rstrip(b'\0') == b'can1'
        result = bytearray(data);struct.pack_into('H', result, 16, flags)
        return bytes(result)
    monkeypatch.setattr(fcntl, 'ioctl', ioctl)
    s = object.__new__(RSStatus)
    s.bus = SimpleNamespace(getsockname=lambda: ('can1',), fileno=lambda: 42)
    assert s._link_is_up() is expected


def test_status_timeout_keeps_one_receive_deadline_and_identifies_missing_motor(monkeypatch):
    import rebot_vr_mock.rs_status as module

    clock = [0.]

    class Bus:
        timeout = .08

        def gettimeout(self):
            return self.timeout

        def settimeout(self, timeout):
            self.timeout = timeout

        def recvmsg(self, *args):
            if clock[0] == 0.:
                clock[0] = .014
                return packet(10.001, mode=0, fault=0, motor=7)
            assert self.timeout == pytest.approx(.006)
            clock[0] += self.timeout
            raise TimeoutError('timed out')

    monkeypatch.setattr(module.time, 'time', lambda: 10. + clock[0])
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    status = object.__new__(RSStatus)
    status.channel = 'can1'
    status.bus = Bus()
    with pytest.raises(TimeoutError, match=r'Motor 7.*can1.*mode 2') as exc:
        status([7], 10., 2, timeout_s=.02)
    assert exc.value.observed_modes == {7: 0}
    assert clock[0] == pytest.approx(.02) and status.bus.timeout == .08


@pytest.mark.parametrize("motor,model,vmax,tmax", [
    (1, "rs-06", 50., 36.), (2, "rs-06", 50., 36.), (3, "rs-06", 50., 36.),
    (4, "rs-00", 33., 14.), (5, "rs-00", 33., 14.), (6, "rs-00", 33., 14.),
    (7, "rs-00", 33., 14.),
])
def test_type2_feedback_matches_motorbridge_catalog_and_wire_order(monkeypatch, motor, model, vmax, tmax):
    import rebot_vr_mock.rs_status as module
    monkeypatch.setattr(module.time, 'time', lambda: 10.03)
    status = fake_receiver(None)
    for n, (speed, torque) in enumerate(((0x7fff, 0x7fff), (0, 0xfffe), (0xfffe, 0),
                                          (0x3456, 0xabcd), (0xffff, 0xffff))):
        frame, anc, *_ = packet(10.01 + n * .001, mode=2, motor=motor, fault=0)
        frame = frame[:8] + struct.pack(">HHHH", 0x1234, speed, torque, 321)
        _, stamp = status._decode(frame, anc)
        assert status.latest(motor) == dict(motor_id=motor, mode=2, flags=0, temperature=32.1, received=stamp)
        sample = status.feedback_diagnostics(motor, stamp)
        assert sample["motor_model"] == model
        assert sample["speed_rad_s"] == pytest.approx((speed - 32767) * vmax / 32767)
        assert sample["torque_nm"] == pytest.approx((torque - 32767) * tmax / 32767)


def test_feedback_diagnostics_require_same_fresh_timestamp(monkeypatch):
    import rebot_vr_mock.rs_status as module
    monkeypatch.setattr(module.time, 'time', lambda: 10.03)
    status = fake_receiver(None)
    assert not status.feedback_diagnostics(2, 10.02)
    for t in (10.02, 10.01):
        data, anc, *_ = packet(t, motor=2)
        status._decode(data, anc)
    assert not status.feedback_diagnostics(2, 10.01)
    assert not status.feedback_diagnostics(3, 10.02)
    assert status.feedback_diagnostics(2, 10.02)["torque_nm"] == -36.
    monkeypatch.setattr(module.time, 'time', lambda: 10.2)
    assert not status.feedback_diagnostics(2, 10.02)


def test_contact_feedback_requires_all_current_type2_acks(monkeypatch):
    status=fake_receiver(None)
    monkeypatch.setattr('time.time',lambda:100.05)
    for i in range(1,7):
        frame,anc,*_=packet(100.+.001*i,mode=2,fault=0,motor=i)
        status._decode(frame,anc)
    sample=status.arm_feedback([.2]*6)
    assert sample['stamp']==pytest.approx(100.001)
    assert sample['torque_nm']==[-36.]*3+[-14.]*3
    assert sample['gravity_nm']==[.2]*6
    assert status.arm_feedback([0]*6,now=101.) is None
    status.reports[3]['flags']=2
    assert status.arm_feedback([0]*6) is None
