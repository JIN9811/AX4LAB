"""Simulated CAN only. Stale link diagnostics cannot substitute for a running HOLD."""
import json
import time
from test_link_recovery import make, node, sample, sink, SIDES
from rebot_vr_mock.hardware_observation import POSITION_TIMEOUT
import pytest

MISSING='Motor 3 on can1: no fresh mode 2 status'


def restart(node, tmp_path, *, blocked=True, change=None):
    n=make(node,tmp_path)
    n.hold_requested=False
    n.args.startup_reset_if_off=False
    n.args.command=None
    n.args.reconnect_fault=None
    old=dict(fault='left: '+MISSING, side_schema=sink.SIDE_SCHEMA, released_sides=[],
             side_errors=dict(left=POSITION_TIMEOUT), link_recovery_blocked=blocked,
             first_fault_timing=dict(left=dict(timestamp=time.time()-3600,error=MISSING)),
             motor_recovery=dict(incident=None,attempted=[],status=dict(busy=False,phase='IDLE')))
    if change:change(old)
    (tmp_path/'motor-control-state.json').write_text(json.dumps(old))
    n.load_control_state()
    n.prepare_feedback_restart()
    return n


def no_output(n):
    assert not n.sessions and not n.grippers and n.manual_enable
    assert not any(m.calls for r in n.readers.values() for m in r.motors)


@pytest.mark.parametrize('blocked',[False,True])
def test_cold_feedback_retires_verified_stopped_timeout_without_motor_reset(node,tmp_path,blocked):
    n=restart(node,tmp_path,blocked=blocked)
    n.status_readers['right'].mode=0
    sample(n)
    assert n.fault and n.hold_requested and n.link.streak==1
    sample(n)
    assert not n.fault and n.released_sides==set(SIDES)
    record=json.loads((tmp_path/'motor-control-state.json').read_bytes())
    assert record['last_link_recovery']['side_errors']=={'left':POSITION_TIMEOUT}
    assert record['last_link_recovery']['phase']=='stopped' and not record['fault']
    no_output(n)


def test_cold_feedback_no_target_invention_for_powered_motors(node,tmp_path):
    n=restart(node,tmp_path)
    n.status_readers['left'].mode=2
    sample(n);sample(n)
    assert n.link.state['phase']=='handoff_required'
    assert n.link.state['running']==dict(left=7,right=7)
    assert n.fault and n.hold_requested and not n.resume_targets and not n.link.pending
    no_output(n)


@pytest.mark.parametrize('error',['mode','motor','unknown','previous','unconfirmed','interrupted','flag','stale','missing','tracking','release'])
def test_restart_ignores_neither_faults_nor_bad_frames(node,tmp_path,error):
    def change(old):
        if error=='mode':old['side_errors']['left']='Motor 3 on can1: mode 0'
        if error=='motor':old['motor_recovery']['incident']={'side':'left','motor_id':3,'flags':2}
        if error=='unknown':old['first_fault_timing']['left']['omitted_transitions']=1
        if error=='previous':old['first_fault_timing']['left']['subsequent']=[{'error':'overcurrent'}]
        if error=='unconfirmed':old['off_unconfirmed']=['left']
        if error=='interrupted':old['first_fault_timing']['left']['at_fault']={'tracking':{'left':True}}
        if error=='release':old['released_sides']=['left']
    n=restart(node,tmp_path,change=change)
    n.status_readers['right'].mode=0
    if error=='tracking':n.tracking['left']=True
    if error=='flag':n.status_readers['left'].flags=4
    if error=='stale':n.status_readers['right'].stale=True
    if error=='missing':n.readers['left'].motors.pop()
    sample(n);sample(n)
    assert n.fault and not n.resume_targets and not n.link.history
    no_output(n)


def test_fault_flags_persist_across_another_boot(node,tmp_path):
    n=restart(node,tmp_path)
    n.status_readers['left'].flags=2
    sample(n)
    assert n.link.reported_fault and n.fault
    n.status_readers['left'].flags=0
    n.status_readers['right'].mode=0
    n.link=sink.LinkRecovery()
    n.load_control_state()
    n.prepare_feedback_restart()
    sample(n);sample(n)
    assert n.link.reported_fault and n.fault and not n.link.reader_restart
    no_output(n)


def test_ordinary_planning_boot_loads_proven_checkpoint_and_never_drives(node,tmp_path):
    n=make(node,tmp_path)
    n.args.manual_enable=True
    n.args.preserve_planning_support=True
    n.args.reconnect_fault=None
    for reader in n.status_readers.values():reader.mode=0
    n.start_motors()
    from test_link_recovery import tick
    tick(n)
    n.record_fault(RuntimeError(MISSING),'left')
    record=json.loads((tmp_path/'motor-control-state.json').read_text())
    assert record['link_hold_checkpoint']
    n.sessions.clear()
    n.grippers.clear()
    for reader in n.readers.values():
        for m in reader.motors:m.calls.clear()
    for reader in n.status_readers.values():reader.mode=2
    n.link=sink.LinkRecovery()
    n.load_control_state()
    n.prepare_feedback_restart()
    sample(n);sample(n)
    assert not n.fault and n.hold_requested and n.link.history['phase']=='handoff_prepared'
    assert set(n.resume_targets)==set(SIDES)
    no_output(n)

def test_planning_measured_restart_no_saved_target_and_no_automatic_output(node,tmp_path):
    n=restart(node,tmp_path)
    n.args.measured_start=True
    n.status_readers['left'].mode=2
    sample(n);sample(n)
    assert n.link.state['phase']=='measured_ready'
    assert not n.fault and n.hold_requested and not n.resume_targets
    no_output(n)


@pytest.mark.parametrize("read_only", [True, False])
def test_new_reader_after_usb_removal_during_idle_timeout(node, tmp_path, read_only):
    from test_link_recovery import UNBOUND
    from rebot_vr_mock.link_recovery import retained_feedback_gap

    def change(old):
        error = UNBOUND if read_only else UNBOUND.replace('robstride_get_param_f32_host_id', 'send_mit')
        old['side_errors']['left'] = error
        old['first_fault_timing']['left']['subsequent'] = [
            dict(error=POSITION_TIMEOUT), dict(error=error, read_failures=[dict(error=error)])]
        assert not retained_feedback_gap(old['fault'], old['first_fault_timing'], old['side_errors'])

    n = restart(node, tmp_path, change=change)
    n.args.measured_start = True
    n.status_readers['left'].mode = 2
    sample(n)
    assert n.fault
    sample(n)
    if read_only:
        assert not n.fault and n.link.state['phase'] == 'measured_ready'
    else:
        assert n.fault and not n.link.reader_restart
    no_output(n)
