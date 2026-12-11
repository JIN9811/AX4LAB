"""Recovery command ordering and fail-closed behavior on fake CAN only."""
import importlib.util
import uuid
from types import SimpleNamespace
import pytest
from rebot_vr_mock.hardware_hold import HoldSession
from test_hardware_hold import Reader


@pytest.fixture
def rig():
    assert importlib.util.find_spec('rebot_vr_mock.motor_recovery'), 'Per-motor recovery transaction is missing'
    from rebot_vr_mock.motor_recovery import MotorRecovery
    clock = [10.]
    saved = []
    recovery = MotorRecovery(lambda state: saved.append(state), clock=lambda: clock[0], wall=lambda: clock[0])
    reader = Reader()
    session = HoldSession(reader, lambda *a: {})
    session.touched = reader.motors[:6]
    session.target = [.3, .4, .5, .2, .1, .2]
    session.feedforward = [1., 2., 3., 4., 5., 6.]
    session.isolated = {2}
    for motor in reader.motors:
        motor.clear_error = lambda m=motor: m.calls.append(('clear',))
        motor.robstride_set_active_report = lambda value, m=motor: m.calls.append(('report', value))
    recovery.note_fault('left', 2, 16)
    report = dict(mode=0, flags=16, temperature=35., received=10.)
    def step(dt=.02, **changes):
        clock[0] += dt
        report.update(received=clock[0], **changes)
        recovery.tick(session, report, reader.q[:6], clock[0], support=2.)
    return SimpleNamespace(recovery=recovery, reader=reader, session=session, report=report,
                           clock=clock, step=step, saved=saved)


def clear_once(rig):
    rig.recovery.start()
    for _ in range(30): rig.step()
    assert rig.reader.motors[1].calls.count(('clear',)) == 1
    assert rig.recovery.status()['phase'] == 'WAIT_CLEAR'


def test_only_faulted_joint_recovers_after_new_ack_with_measured_support(rig):
    original = (list(rig.session.target), list(rig.session.feedforward), rig.session.gains)
    clear_once(rig)
    assert rig.recovery.status()['attempt_id'] == uuid.uuid5(uuid.NAMESPACE_URL,
        'motor-recovery:'+rig.recovery.incident['id']).hex
    assert rig.saved[-1]['attempted'] == [rig.recovery.incident['id']]
    rig.step(flags=0)
    assert ('enable',) not in rig.reader.motors[1].calls
    rig.step(flags=0)
    assert rig.reader.motors[1].calls.count(('enable',)) == 1
    assert ('mit', (.01, 0., 150., 10., 2.)) in rig.reader.motors[1].calls
    for _ in range(30): rig.step(mode=2, flags=0)
    assert rig.recovery.status()['phase'] == 'READY'
    assert rig.recovery.status()['busy'] and rig.recovery.status()['homing_allowed']
    assert rig.session.isolated == set()
    for i in (0, 2, 3, 4, 5):
        assert rig.session.target[i] == original[0][i]
        assert rig.session.feedforward[i] == original[1][i]
        assert not rig.reader.motors[i].calls
    assert not any(c[0] == 'disable' for m in rig.reader.motors for c in m.calls)


@pytest.mark.parametrize('changes', [dict(mode=2), dict(mode=1), dict(flags=1), dict(flags=4),
    dict(flags=8), dict(flags=32), dict(flags=63), dict(temperature=60.), dict(temperature=float('nan'))])
def test_unsafe_report_blocks_clear_and_enable(rig, changes):
    rig.recovery.start(); rig.step(**changes)
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert not any(c[0] in ('clear', 'enable') for m in rig.reader.motors for c in m.calls)


def test_moving_motor_never_clears_and_transaction_is_bounded(rig):
    rig.recovery.start()
    for i in range(180):
        rig.reader.q[1] = .04 * (i % 2)
        rig.step()
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert ('clear',) not in rig.reader.motors[1].calls


def test_preclear_status_cannot_ack_clear_and_no_enable_on_timeout(rig):
    clear_once(rig)
    old = dict(rig.report)
    for _ in range(60):
        rig.clock[0] += .02
        rig.recovery.tick(rig.session, old, rig.reader.q[:6], rig.clock[0], support=2.)
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert ('enable',) not in rig.reader.motors[1].calls


def test_cancel_after_clear_prevents_enable_and_duplicate_attempt_across_restart(rig):
    from rebot_vr_mock.motor_recovery import MotorRecovery
    clear_once(rig); rig.recovery.cancel()
    for _ in range(20): rig.step(flags=0)
    assert ('enable',) not in rig.reader.motors[1].calls
    rig.recovery.finish()
    with pytest.raises(RuntimeError, match='attempt'): rig.recovery.start()
    restored = MotorRecovery(lambda _: None, restored=rig.saved[-1], clock=lambda: 99., wall=lambda: 99.)
    with pytest.raises(RuntimeError, match='attempt'): restored.start()


def test_cancel_after_enable_keeps_support_and_never_disables(rig):
    clear_once(rig); rig.step(flags=0); rig.step(flags=0)
    rig.recovery.cancel()
    assert rig.recovery.status()['phase'] == 'CANCELED'
    assert not rig.recovery.status()['homing_allowed']
    # An enabled motor returns to the normal supporting loop even on cancellation.
    assert 2 not in rig.session.isolated
    assert rig.session.target[1] == .01
    assert rig.session.feedforward[1] == 2.
    assert not any(c[0] == 'disable' for m in rig.reader.motors for c in m.calls)


def test_persistence_failure_prevents_any_recovery_command(rig):
    def fail(_): raise OSError('disk full')
    rig.recovery.persist = fail
    with pytest.raises(OSError): rig.recovery.start()
    assert not rig.reader.motors[1].calls
    assert not rig.recovery.status()['homing_allowed']


def test_second_motor_fault_or_lost_feedback_invalidates_inflight_attempt(rig):
    clear_once(rig)
    rig.recovery.note_fault('right', 3, 2)
    rig.step(flags=0)
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert ('enable',) not in rig.reader.motors[1].calls


def test_old_position_sample_blocks_reactivation(rig):
    clear_once(rig)
    rig.clock[0] += .2
    rig.recovery.tick(rig.session, dict(rig.report, flags=0, received=rig.clock[0]),
                      rig.reader.q[:6], rig.clock[0]-.2, support=2.)
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert ('enable',) not in rig.reader.motors[1].calls


def test_enable_uses_newest_measured_position_not_previous_tick(rig):
    clear_once(rig); rig.step(flags=0)
    rig.reader.q[1] = .015
    rig.step(flags=0)
    assert rig.session.target[1] == .015
    assert rig.reader.motors[1].calls[-1] == ('mit', (.015, 0., 150., 10., 2.))


@pytest.mark.parametrize('operation', ['clear_error', 'enable'])
def test_uncertain_command_transport_is_never_retried(rig, operation):
    calls = []
    def fail():
        calls.append(operation)
        raise OSError('CAN transport failed after submission')
    setattr(rig.reader.motors[1], operation, fail)
    rig.recovery.start()
    for _ in range(80):
        changes = {'flags':0} if rig.recovery.status()['phase'] in ('WAIT_CLEAR','PREPARED') else {}
        rig.step(**changes)
    assert calls == [operation]
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert not rig.recovery.status()['homing_allowed']
    assert not any(c[0] == 'disable' for m in rig.reader.motors for c in m.calls)


def test_cleanup_cancel_preserves_original_failure_reason(rig):
    rig.recovery.start(); rig.step(temperature=75.)
    before = rig.recovery.status()
    rig.recovery.cancel(); rig.recovery.finish()
    assert rig.recovery.status()['phase'] == 'FAILED'
    assert rig.recovery.status()['message'] == before['message']


def test_shutdown_signal_between_preload_and_enable_blocks_enable(rig):
    clear_once(rig); rig.step(flags=0)
    send = rig.reader.motors[1].send_mit
    def interrupt(*args):
        send(*args)
        rig.recovery.cancel_requested = True
    rig.reader.motors[1].send_mit = interrupt
    rig.step(flags=0)
    assert ('enable',) not in rig.reader.motors[1].calls
    assert rig.recovery.status()['phase'] == 'CANCELED'


def test_slow_preload_cannot_enable_with_now_stale_position(rig):
    clear_once(rig); rig.step(flags=0)
    send = rig.reader.motors[1].send_mit
    def slow(*args):
        send(*args); rig.clock[0] += .2
    rig.reader.motors[1].send_mit = slow
    rig.step(flags=0)
    assert ('enable',) not in rig.reader.motors[1].calls
    assert rig.recovery.status()['phase'] == 'FAILED'


def test_lease_revocation_during_preload_is_checked_again_before_enable(rig):
    clear_once(rig); rig.step(flags=0)
    allowed = [True]
    send = rig.reader.motors[1].send_mit
    def revoke(*args):
        send(*args); allowed[0] = False
    rig.reader.motors[1].send_mit = revoke
    rig.clock[0] += .02
    rig.recovery.tick(rig.session, dict(rig.report, flags=0, received=rig.clock[0]),
        rig.reader.q[:6], rig.clock[0], support=2., permit=lambda: allowed[0])
    assert ('enable',) not in rig.reader.motors[1].calls
    assert rig.recovery.status()['phase'] == 'CANCELED'
