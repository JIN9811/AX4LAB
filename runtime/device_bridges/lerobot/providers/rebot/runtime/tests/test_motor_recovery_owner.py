"""Actual motor-owner callbacks with fake CAN in isolated ROS domain only."""
import json
import time
import uuid
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node, tick, sink


@pytest.fixture
def owner(node, tmp_path):
    n = node
    n.args.state_file = str(tmp_path/'motor-control-state.json')
    n.preserve_planning_support = True
    n.start_motors()
    n.status_readers['left'].bad = 2
    tick(n)
    return n


def heartbeat(n, phase='RECOVERING', attempt=None):
    incident = n.recovery.incident
    attempt = attempt or uuid.uuid5(uuid.NAMESPACE_URL, 'motor-recovery:'+incident['id']).hex
    n.recovery_heartbeat(NS(data=json.dumps(dict(busy=True, phase=phase, attempt_id=attempt, timestamp=time.time()))))


def test_owner_records_stable_incident_and_rejects_start_without_fresh_coordinator(owner):
    n = owner
    assert hasattr(n, 'recovery'), 'Owner has no conditional recovery interface'
    first = n.recovery.incident['id']
    n.record_fault(sink.MotorFault(2, 16), 'left')
    assert n.recovery.incident['id'] == first
    result = n.recovery_start(None, NS())
    assert not result.success
    assert not any(c[0] in ('clear', 'disable') for r in n.readers.values() for m in r.motors for c in m.calls)


def test_recovery_interlock_rejects_manual_commands_and_unscoped_status(owner):
    n = owner
    assert hasattr(n, 'recovery'), 'Owner has no conditional recovery interlock'
    heartbeat(n)
    assert n.recovery_start(None, NS()).success
    before = [list(m.calls) for r in n.readers.values() for m in r.motors]
    assert not n.manual_torque('both', NS(data=False), NS()).success
    assert not n.reset_errors('both', NS(), NS()).success
    assert not n.teach('left', NS(data=True), NS()).success
    assert not n.teach_finger('left', NS(data=True), NS()).success
    assert not n.planning_finger('left', NS(data=True), NS()).success
    n.vr_status(NS(data=json.dumps(dict(backend='mock', side_schema=sink.SIDE_SCHEMA,
        mode='TELEOP', allowed={'left':True, 'right':True}))))
    assert n.hold_requested and not any(n.lease.allowed.values())
    assert [list(m.calls) for r in n.readers.values() for m in r.motors] == before


def test_canceling_or_stale_coordinator_revokes_pending_enable(owner):
    n = owner
    assert hasattr(n, 'recovery'), 'Owner has no coordinator lease guard'
    heartbeat(n); assert n.recovery_start(None, NS()).success
    heartbeat(n, 'CANCELING')
    assert n.recovery.status()['phase'] == 'CANCELED'
    assert not n.recovery.status()['homing_allowed']
    assert n.hold_requested


def test_recovery_state_persists_attempt_before_any_clear(owner):
    n = owner
    assert hasattr(n, 'recovery'), 'Owner recovery persistence missing'
    heartbeat(n); assert n.recovery_start(None, NS()).success
    from pathlib import Path
    saved = json.loads(Path(n.args.state_file).read_text())['motor_recovery']
    assert saved['attempted'] == [n.recovery.incident['id']]
    assert saved['status']['attempt_id'] == n.recovery.status()['attempt_id']
    assert not any(c[0] == 'clear' for r in n.readers.values() for m in r.motors for c in m.calls)


def recover(n):
    heartbeat(n); assert n.recovery_start(None, NS()).success
    clock = [time.monotonic()]
    n.recovery.clock = lambda: clock[0]
    n.recovery.wall = lambda: clock[0]
    for motor in n.readers['left'].motors:
        motor.clear_error = lambda m=motor: m.calls.append(('clear',))
    report = dict(mode=0, flags=16, temperature=35., received=clock[0])
    n.status_readers['left'].drain = lambda: None
    n.status_readers['left'].latest = lambda mid: dict(report)
    for _ in range(70):
        clock[0] += .02; report['received'] = clock[0]
        if n.recovery.status()['phase'] in ('WAIT_CLEAR','PREPARED'): report['flags'] = 0
        if n.recovery.status()['phase'] in ('WAIT_RUNNING','VERIFYING'): report['mode'] = 2
        observations = {s:(r.q[:], None, clock[0]) for s,r in n.readers.items()}
        n.advance_recovery(observations)
    n.status_readers['left'].bad = None
    assert n.recovery.status()['phase'] == 'READY'


def test_reset_only_restores_isolated_joint_without_home_or_torque_cycle(owner):
    n=owner
    assert n.isolated_reset_side()=='left'
    before={side:[len(m.calls) for m in r.motors] for side,r in n.readers.items()}
    recover(n)
    heartbeat(n,'FINALIZING')
    assert n.recovery_home_mode(NS(data=False),NS()).success
    assert n.recovery_finish(None,NS()).success
    assert not n.fault and not n.recovery_busy() and n.hold_requested and not n.recovery_home
    assert n.isolated_reset_side() is None
    for side,reader in n.readers.items():
        for i,m in enumerate(reader.motors):
            commands=[c[0] for c in m.calls[before[side][i]:] if c[0] in ('clear','enable','disable')]
            assert commands==(['clear','enable'] if side=='left' and i==1 else [])


def test_owner_success_homing_scope_and_finalizing_keep_recovered_hold(owner):
    n = owner
    recover(n)
    assert not n.fault and n.hold_requested and n.recovery_busy()
    assert not n.recovery_home_mode(NS(data=True), NS()).success
    heartbeat(n, 'HOMING')
    assert n.recovery_home_mode(NS(data=True), NS()).success
    n.vr_status(NS(data=json.dumps(dict(backend='mock', side_schema=sink.SIDE_SCHEMA,
        mode='TELEOP', allowed={'left':True, 'right':True},
        recovery_attempt_id=n.recovery.status()['attempt_id']))))
    assert all(n.lease.allowed.values())
    heartbeat(n, 'FINALIZING')
    assert n.recovery.status()['phase'] == 'READY'
    assert not n.recovery.status()['homing_allowed']
    assert n.hold_requested
    assert n.recovery_finish(None, NS()).success
    assert n.recovery.status()['phase'] == 'READY' and not n.recovery_busy()
    assert n.recovery.incident is None
    assert not any(c[0] == 'disable' for r in n.readers.values() for m in r.motors for c in m.calls)


def test_expired_home_lease_holds_before_next_control_transmission(owner):
    n = owner; recover(n)
    heartbeat(n, 'HOMING'); assert n.recovery_home_mode(NS(data=True), NS()).success
    n.lease.status('HOLD', {'left':False, 'right':False}, time.monotonic())
    n.vr_status(NS(data=json.dumps(dict(backend='mock', side_schema=sink.SIDE_SCHEMA,
        mode='TELEOP', allowed={'left':True, 'right':True},
        recovery_attempt_id=n.recovery.status()['attempt_id']))))
    held = list(n.sessions['right'].target)
    n.lease.values = {side:tuple(n.sessions[side].target+[0.]) for side in n.sessions}
    n.lease.values['right'] = tuple([held[0]+.01]+held[1:]+[0.])
    n.lease.reference_time = time.monotonic()
    n.tracking['right'] = True
    n.recovery_lease = (n.recovery_lease[0], time.monotonic()-2.1)
    tick(n)
    assert n.sessions['right'].target == held
    assert n.recovery.status()['phase'] == 'CANCELED' and n.hold_requested


def test_new_fault_after_recovery_is_failed_and_cannot_home(owner):
    n = owner; recover(n)
    n.record_fault(sink.MotorFault(3, 2), 'right')
    assert n.recovery.status()['phase'] == 'FAILED'
    assert not n.recovery.status()['homing_allowed']
    assert n.fault and n.hold_requested


@pytest.mark.parametrize('age', [2.1, -5., None])
def test_old_future_or_unstamped_coordinator_message_cannot_start(owner, age):
    n = owner
    data = dict(busy=True, phase='RECOVERING', attempt_id=uuid.uuid5(uuid.NAMESPACE_URL,
        'motor-recovery:'+n.recovery.incident['id']).hex)
    if age is not None: data['timestamp'] = time.time()-age
    n.recovery_heartbeat(NS(data=json.dumps(data)))
    assert not n.recovery_start(None, NS()).success


def test_regressing_coordinator_timestamp_revokes_attempt(owner):
    n = owner; heartbeat(n)
    assert n.recovery_start(None, NS()).success
    old = dict(n.recovery_lease[0]); old['timestamp'] -= .2
    n.recovery_heartbeat(NS(data=json.dumps(old)))
    assert n.recovery.status()['phase'] == 'CANCELED'


def test_delayed_homing_after_finalizing_cannot_reopen_permit(owner):
    n = owner; recover(n)
    heartbeat(n, 'FINALIZING'); heartbeat(n, 'HOMING')
    assert not n.recovery_home_mode(NS(data=True), NS()).success
    assert n.hold_requested and not n.recovery.status()['homing_allowed']


def test_new_motor_fault_after_successful_finish_has_new_incident(owner):
    n = owner; recover(n)
    previous = n.recovery.incident['id']
    heartbeat(n, 'FINALIZING'); tick(n)
    assert n.recovery.status()['phase'] == 'READY'
    n.recovery_finish(None, NS())
    n.record_fault(sink.MotorFault(3, 16), 'right')
    assert n.recovery.incident['id'] != previous
    assert previous in n.recovery.attempted
    new_id = n.recovery.incident['id']
    n.record_fault(sink.MotorFault(3, 16), 'right')
    assert n.recovery.incident['id'] == new_id
    assert not n.sessions['left'].isolated, 'New incident must not reuse the previous motor session'


def test_finish_ignores_old_homing_status_until_new_ordinary_task(owner):
    n = owner; recover(n)
    heartbeat(n, 'HOMING'); assert n.recovery_home_mode(NS(data=True), NS()).success
    tagged = dict(backend='mock', side_schema=sink.SIDE_SCHEMA, mode='TELEOP',
        allowed={'left':True, 'right':True}, recovery_attempt_id=n.recovery.status()['attempt_id'])
    n.vr_status(NS(data=json.dumps(tagged)))
    heartbeat(n, 'FINALIZING'); n.recovery_finish(None, NS())
    n.vr_status(NS(data=json.dumps(tagged)))
    assert n.hold_requested and not any(n.lease.allowed.values())
    ordinary = dict(tagged); ordinary.pop('recovery_attempt_id')
    n.vr_status(NS(data=json.dumps(ordinary)))
    assert n.hold_requested, 'An idle acknowledgment is required after recovery'
    n.vr_status(NS(data=json.dumps(dict(ordinary, mode='HOLD', allowed={'left':False, 'right':False}))))
    n.vr_status(NS(data=json.dumps(ordinary)))
    assert not n.hold_requested and all(n.lease.allowed.values())


def test_signal_exit_request_performs_no_can_calls(owner):
    n = owner; heartbeat(n); n.recovery_start(None, NS())
    n.recovery.motor = n.readers['left'].motors[1]
    calls = []
    n.recovery.motor.robstride_set_active_report = calls.append
    n.recovery.reporting = True
    n.request_exit()
    assert calls == [], 'Signal path may only set cancellation flags'


def test_failed_home_cleanup_latches_fault_without_disabling_or_losing_manual_off(owner):
    n = owner; recover(n)
    support = {s:(list(o.target), o.gains, list(o.feedforward)) for s,o in n.sessions.items()}
    before = [list(m.calls) for r in n.readers.values() for m in r.motors]
    n.recovery_cancel(None, NS()); assert n.recovery_finish(None, NS()).success
    assert n.fault.startswith('Recovery incomplete:') and n.hold_requested
    assert not n.recovery_busy()
    assert {s:(list(o.target), o.gains, list(o.feedforward)) for s,o in n.sessions.items()} == support
    assert [list(m.calls) for r in n.readers.values() for m in r.motors] == before
    assert n.manual_torque('left', NS(data=False), NS()).success
    assert all(('disable',) in m.calls for m in n.readers['left'].motors)


def test_owner_restart_after_ready_before_finish_latches_incomplete_recovery(owner):
    n = owner; recover(n)
    restarted = sink.MotorSink(NS(drive=False, status_file=None, state_file=n.args.state_file))
    try:
        assert restarted.fault.startswith('Recovery incomplete:')
        assert restarted.hold_requested
        assert not restarted.recovery_busy()
        assert not restarted.recovery.status()['homing_allowed']
    finally:
        restarted.close(); restarted.destroy_node()


def test_failure_latch_is_persisted_in_same_write_that_releases_busy(owner):
    n = owner; recover(n)
    n.recovery_cancel(None, NS())
    writes = []
    save = n.save_control_state
    def record():
        writes.append((n.recovery_saved['status']['busy'], n.fault))
        save()
    n.save_control_state = record
    assert n.recovery_finish(None, NS()).success
    assert all(fault for busy,fault in writes if not busy)


def test_explicit_manual_reset_clears_incomplete_recovery_latch(owner):
    from test_manual_torque import prepare_reset
    n = owner; recover(n)
    n.recovery_cancel(None, NS()); n.recovery_finish(None, NS())
    prepare_reset(n)
    assert n.reset_errors('both', NS(), NS()).success
    assert not n.fault
    assert n.recovery.status()['phase'] == 'IDLE'
    assert n.recovery.incident is None
