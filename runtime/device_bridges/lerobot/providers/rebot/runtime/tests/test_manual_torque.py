"""Manual requests only; fake motors and isolated ROS domain."""
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node, tick, load

def request(n, side, enabled):
    return n.manual_torque(side, NS(data=enabled), NS())

def test_off_targets_only_selected_arm_and_cannot_auto_reenable(node):
    n=node;n.start_motors()
    assert request(n,'left',False).success
    for m in n.readers['left'].motors:assert ('disable',) in m.calls
    for m in n.readers['right'].motors:assert ('disable',) not in m.calls
    counts=[len(m.calls) for m in n.readers['left'].motors]
    tick(n);tick(n)
    assert counts==[len(m.calls) for m in n.readers['left'].motors]
    assert n.hold_requested

def test_on_from_measured_pose_keeps_owner_and_holds(node):
    n=node;n.readers['left'].q[0]=.3
    result=request(n,'left',True)
    assert result.success, result.message
    assert n.sessions['left'].target[0]==.3 and n.hold_requested
    before=len(n.readers['left'].motors[0].calls)
    tick(n);tick(n)
    assert len(n.readers['left'].motors[0].calls)>before
    assert not n.fault
    assert not any(m.calls for m in n.readers['right'].motors)

def test_on_rejects_latched_fault_without_clear_or_enable(node):
    n=node;n.fault='motor 2 fault 16'
    assert not request(n,'both',True).success
    assert not any(m.calls for r in n.readers.values() for m in r.motors)

def test_failed_off_continues_selected_releases_but_never_resumes(node):
    n=node;n.start_motors()
    def fail():raise TimeoutError('no ack')
    n.readers['left'].motors[0].disable=fail
    assert not request(n,'left',False).success
    assert ('disable',) in n.readers['left'].motors[6].calls
    counts=[len(m.calls) for m in n.readers['left'].motors]
    tick(n)
    assert counts==[len(m.calls) for m in n.readers['left'].motors]
    assert n.fault

def test_reenable_after_explicit_release(node):
    n=node;n.start_motors()
    assert request(n,'left',False).success
    n.readers['left'].q[0]=.2
    assert request(n,'left',True).success
    tick(n)
    assert n.sessions['left'].target[0]==.2


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('opening',[-.02,7.05])
def test_manual_enable_persists_gripper_hold_before_first_tick(node,tmp_path,side,opening):
    import json
    from rebot_vr_mock.gripper_width import travel_profile
    n=node;n.args.state_file=str(tmp_path/'state.json')
    n.readers[side].profile=travel_profile(side)
    n.readers[side].gripper_zero_native=n.readers[side].profile[0]
    n.readers[side].q[6]=opening
    result=request(n,side,True)
    assert result.success,result.message
    saved=json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    assert side in saved, 'A short ON command must retain the acknowledged gripper HOLD'
    assert saved[side]['gripper']['target']==[opening]
    assert saved[side]['gripper']['measured']==[opening]
    # A new command adopts the running motors without enable/zero/turn loss.
    n.sessions.clear();n.grippers.clear();n.resume_targets={};n.load_control_state()
    n.status_readers[side]=lambda ids,*args,**kw:{mid:2 for mid in ids}
    n.status_readers[side].close=lambda:None
    counts=[len(m.calls) for m in n.readers[side].motors]
    assert request(n,side,True).success
    assert n.grippers[side].target==opening
    assert len(n.readers[side].motors[6].calls)==counts[6]

def test_torque_client_never_starts_or_opens_can(monkeypatch):
    m=load('physical');calls=[]
    monkeypatch.setattr(m,'matching_processes',lambda p:[99] if p==m.OWNER else [])
    monkeypatch.setattr(m,'owner_state',lambda:{'side_schema':m.SIDE_SCHEMA})
    monkeypatch.setattr(m,'run',lambda *a,**kw:(calls.append(a) or NS(stdout='success=True')))
    m.torque('off','left')
    assert len(calls)==1 and '/hardware/torque/left' in calls[0][-1]
    assert 'data: false' in calls[0][-1]

def test_partial_enable_failure_does_not_enable_next_arm_or_release_healthy(node):
    n=node
    def fail():raise TimeoutError('enable failed')
    n.readers['left'].motors[2].enable=fail
    assert not request(n,'both',True).success
    assert not any(m.calls for m in n.readers['right'].motors)
    assert not any(c[0]=='disable' for r in n.readers.values() for m in r.motors for c in m.calls)
    before=len(n.readers['left'].motors[0].calls);tick(n)
    assert len(n.readers['left'].motors[0].calls)>before
    assert n.grippers['left'].isolated

def test_read_only_owner_rejects_manual_changes(node):
    n=node;n.args.drive=False
    assert not request(n,'both',False).success
    assert not request(n,'both',True).success
    assert not any(m.calls for r in n.readers.values() for m in r.motors)

def reset_request(n,side):return n.reset_errors(side,NS(),NS())

def prepare_reset(n):
    for r in n.readers.values():
        for m in r.motors:
            m.clear_error=lambda m=m:m.calls.append(('clear',))
    class ResetStatus:
        def __init__(self):self.calls=[]
        def __call__(self,ids,*args,**kwargs):
            self.calls.append(ids)
            return {mid:0 for mid in ids}
        def close(self):pass
    n.status_readers={s:ResetStatus() for s in n.readers}

@pytest.mark.parametrize('side',['left','right','both'])
def test_off_and_reset_include_gripper_without_resolving_its_turn(node,side):
    n=node;prepare_reset(n)
    def unresolved():
        raise ValueError('Gripper encoder turn unresolved')
    for reader in n.readers.values():reader.read=unresolved
    assert request(n,side,False).success
    assert reset_request(n,side).success
    selected=('left','right') if side=='both' else (side,)
    for name,reader in n.readers.items():
        for motor in reader.motors:
            if name in selected:
                assert motor.calls==[('disable',),('clear',)]
            else:
                assert not motor.calls

def test_reset_accepts_actual_off_without_stored_off_record(node):
    n=node;prepare_reset(n)
    assert not n.released_sides
    assert reset_request(n,'both').success
    assert n.released_sides=={'left','right'}
    assert all(m.calls==[('clear',)] for r in n.readers.values() for m in r.motors)

@pytest.mark.parametrize('existing_fault',['','unrelated hardware fault'])
def test_reset_rejection_for_running_motor_does_not_create_hold_or_fault(node,existing_fault):
    n=node;prepare_reset(n)
    n.fault=existing_fault;n.hold_requested=False;n.manual_enable=False
    n.status_readers['left']=lambda ids,*args,**kwargs:{mid:2 for mid in ids}
    n.status_readers['left'].close=lambda:None
    before=dict(n.side_errors)
    result=reset_request(n,'both')
    assert not result.success and 'torque is ON/HOLD' in result.message
    assert n.fault==existing_fault and n.side_errors==before
    assert not n.hold_requested and not n.manual_enable
    assert not any(m.calls for r in n.readers.values() for m in r.motors)

@pytest.mark.parametrize('mode',[2,1,None])
def test_reset_rejects_running_or_unknown_state_even_with_off_record(node,mode):
    n=node;prepare_reset(n);n.released_sides={'left','right'}
    def status(ids,*args,**kwargs):return {mid:mode for mid in ids}
    status.close=lambda:None
    n.status_readers['right']=status
    assert not reset_request(n,'both').success
    assert not any(m.calls for r in n.readers.values() for m in r.motors)

def test_reset_both_clears_latch_only_after_stopped_clean_ack_and_never_enables(node):
    n=node;prepare_reset(n)
    assert request(n,'both',False).success
    n.fault='old fault'
    assert reset_request(n,'both').success
    assert not n.fault and n.hold_requested and n.manual_enable
    for r in n.readers.values():
        for m in r.motors:
            assert m.calls.count(('clear',))==1
            assert ('enable',) not in m.calls
    tick(n)
    assert not n.sessions

def test_reset_failed_stop_preflight_writes_nothing(node):
    n=node;prepare_reset(n);n.released_sides=set(['left','right'])
    def fail(*a,**kw):raise TimeoutError('not stopped')
    fail.close=lambda:None
    n.status_readers['right']=fail
    assert not reset_request(n,'both').success
    assert not any(('clear',) in m.calls for r in n.readers.values() for m in r.motors)

def test_single_arm_reset_does_not_clear_global_latch_or_other_motor(node):
    n=node;prepare_reset(n);n.released_sides.add('left');n.fault='old fault'
    assert reset_request(n,'left').success
    assert n.fault=='old fault'
    assert not any(m.calls for m in n.readers['right'].motors)

def test_failed_reset_keeps_latch(node):
    n=node;prepare_reset(n);n.released_sides=set(['left','right']);n.fault='old fault'
    def fail():raise RuntimeError('reset failed')
    n.readers['left'].motors[1].clear_error=fail
    assert not reset_request(n,'both').success
    assert n.fault
    assert not any(('enable',) in m.calls for r in n.readers.values() for m in r.motors)

def test_reset_cli_uses_trigger_without_torque_on(monkeypatch):
    m=load('physical');calls=[]
    monkeypatch.setattr(m,'matching_processes',lambda p:[99] if p==m.OWNER else [])
    monkeypatch.setattr(m,'owner_state',lambda:{'side_schema':m.SIDE_SCHEMA})
    monkeypatch.setattr(m,'run',lambda *a,**kw:(calls.append(a) or NS(stdout='success=True')))
    m.reset_errors('left')
    assert '/hardware/reset_errors/left' in calls[0][-1]
    assert 'std_srvs/srv/Trigger' in calls[0][-1]

def test_reset_preflight_allows_fault_only_when_mode_is_stopped():
    import time
    from rebot_vr_mock.hardware_hold import status_matches,MotorFault
    now=time.time();faulted_stopped=(2<<24)|(16<<16)|(2<<8)|0xfd
    assert status_matches(faulted_stopped,now,now,now,0,allow_fault=True)==2
    assert status_matches(faulted_stopped|(2<<22),now,now,now,0,allow_fault=True) is None
    with pytest.raises(MotorFault):status_matches(faulted_stopped,now,now,now,0)

@pytest.mark.parametrize('previously_enabled', [False, True])
def test_idle_position_timeout_recovers_without_manual_reset(node, previously_enabled):
    n=node;n.manual_enable=True
    if previously_enabled:
        n.start_motors()
        assert request(n,'both',False).success
    reader=n.readers['right'];read=reader.read
    def fail():raise RuntimeError('parameter 0x7019 not received within 100ms')
    reader.read=fail
    before=[len(m.calls) for r in n.readers.values() for m in r.motors]
    tick(n)
    assert not n.fault, 'An idle observation timeout must not permanently block the next connection'
    assert 'right' not in n.raw
    assert not request(n,'both',True).success
    assert before==[len(m.calls) for r in n.readers.values() for m in r.motors]
    reader.read=read;tick(n)
    assert request(n,'both',True).success
    assert n.sessions['right'].target==reader.q[:6]

def test_active_position_timeout_stays_latched_after_feedback_recovers(node):
    n=node;n.start_motors();reader=n.readers['right'];read=reader.read
    def fail():raise TimeoutError('position timeout')
    reader.read=fail;tick(n)
    assert n.fault and n.hold_requested
    reader.read=read;tick(n)
    assert n.fault and not request(n,'both',True).success
    assert not any(c[0]=='disable' for r in n.readers.values() for m in r.motors for c in m.calls)

def test_idle_feedback_recovery_does_not_clear_existing_motor_fault(node):
    n=node;n.manual_enable=True;n.record_fault(RuntimeError('motor 2 fault 16'),'left')
    tick(n)
    assert n.fault=='left: motor 2 fault 16'
    assert not request(n,'both',True).success


@pytest.mark.parametrize('running_side',[None,'left','right'])
def test_startup_reset_only_when_every_motor_is_confirmed_off(node,running_side):
    n=node;prepare_reset(n)
    probes=[]
    for side in ('left','right'):
        def status(ids,stamp,mode,allow_fault=False,side=side):
            if mode is None:
                assert allow_fault
                probes.extend((side,mid) for mid in ids)
                return {mid:2 if side==running_side and mid==7 else 0 for mid in ids}
            assert len(probes)>=14
            return {mid:0 for mid in ids}
        status.close=lambda:None
        n.status_readers[side]=status
    result=n.startup_reset()
    assert len(probes)>=14
    calls=[c for r in n.readers.values() for m in r.motors for c in m.calls]
    if running_side:
        assert calls==[] and 'skipped' in result
    else:
        assert sum(c[0]=='clear' for c in calls)==14
        assert not any(c[0] in ('enable','mit') for c in calls)
        assert not n.fault and n.released_sides=={'left','right'}


def test_startup_reset_unknown_state_never_releases_or_clears(node):
    n=node;prepare_reset(n)
    def missing(*args,**kwargs):raise TimeoutError('no fresh state')
    stopped=lambda ids,*args,**kwargs:{mid:0 for mid in ids}
    stopped.close=lambda:None
    n.status_readers['left']=stopped
    missing.close=lambda:None
    n.status_readers['right']=missing
    with pytest.raises(TimeoutError,match='fresh state'):n.startup_reset()
    assert not any(m.calls for r in n.readers.values() for m in r.motors)


def test_resume_file_preserves_acknowledged_target_not_measured_pose(node,tmp_path):
    import json
    n=node;n.args.state_file=str(tmp_path/'motor-control-state.json')
    prepare_reset(n)
    assert request(n,'both',True).success
    tick(n)
    n.sessions['left'].target[1]+=.04
    tick(n)
    n.readers['left'].gripper_zero_native=-6.4
    expected=list(n.sessions['left'].ack_target)
    n.save_hold_targets()
    saved=json.loads((tmp_path/'motor-hold-targets.json').read_text())
    assert saved['arms']['left']['arm']['target']==expected
    assert saved['arms']['left']['arm']['measured']==n.raw['left'][:6]
    assert saved['arms']['left']['gripper']['zero_native']==-6.4
    n.resume_targets={};n.save_control_state();n.load_control_state()
    assert n.resume_targets['left']['arm']['target']==expected
    n.attach_resume('left')
    assert n.grippers['left'].resume==saved['arms']['left']['gripper']
    n.released_sides.add('left');n.save_hold_targets()
    saved=json.loads((tmp_path/'motor-hold-targets.json').read_text())
    assert 'left' not in saved['arms']


def test_incompatible_gripper_reference_rejects_on_without_disrupting_other_arm(node):
    n=node
    prepare_reset(n)
    assert request(n,'both',True).success
    assert request(n,'right',False).success
    left=n.sessions['left'];right=n.sessions['right']
    n.readers['right'].gripper_zero_native=-6.4
    n.resume_targets['right']={'gripper':{'target':[4.7],'measured':[-.15]}}
    before=[len(m.calls) for r in n.readers.values() for m in r.motors]
    response=request(n,'right',True)
    assert not response.success and 'reference' in response.message
    assert not n.fault and n.sessions['left'] is left and n.sessions['right'] is right
    assert n.released_sides=={'right'}
    assert before==[len(m.calls) for r in n.readers.values() for m in r.motors]
    tick(n)
    assert len(n.readers['left'].motors[0].calls)>before[0]
