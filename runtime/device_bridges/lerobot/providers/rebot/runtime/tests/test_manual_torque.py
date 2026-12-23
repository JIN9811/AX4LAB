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


@pytest.mark.parametrize('side',['left','right','both'])
def test_repeat_on_is_a_noop_even_while_tracking(node,side):
    node.start_motors()
    node.tracking['right']=True
    node.hold_requested=False
    node.planning_gripper_targets['left']=.5
    assert request(node,side,True).success
    assert node.tracking['right'] and not node.hold_requested
    assert node.planning_gripper_targets['left']==.5
    node.hold_requested=True
    assert request(node,side,True).success and node.hold_requested


@pytest.mark.parametrize('side',['left','right'])
def test_reset_clears_verified_side_only_and_reenables_at_measured_pose(node,side):
    from rebot_vr_mock.hardware_hold import MotorFault
    prepare_reset(node)
    other='right' if side=='left' else 'left'
    node.start_motors()
    peer=node.sessions[other]
    node.record_fault(MotorFault(4,16),side)
    assert request(node,side,False).success
    assert reset_request(node,side).success
    assert not node.fault and not node.side_errors and not node.first_fault_timing
    assert node.recovery.incident is None and node.sessions[other] is peer
    assert side not in node.sessions and side not in node.grippers
    assert not any(c[0] in ('clear','disable') for m in node.readers[other].motors for c in m.calls)
    node.readers[side].q[0]=.1
    assert request(node,side,True).success
    assert node.sessions[side].target[0]==.1

def test_rejected_probe_is_not_a_new_incident(node):
    prepare_reset(node)
    node.record_fault(RuntimeError('left encoder timeout'),'left')
    before=(node.fault,dict(node.side_errors),dict(node.first_fault_timing))
    def missing(*args,**kwargs):raise TimeoutError('CAN reply missing')
    missing.close=lambda:None
    node.status_readers['right']=missing
    result=reset_request(node,'both')
    assert not result.success and 'no reset sent' in result.message
    assert (node.fault,node.side_errors,node.first_fault_timing)==before
    assert not any(m.calls for r in node.readers.values() for m in r.motors)

def test_failed_enable_retains_one_arm_diagnostic(node):
    def fail():raise TimeoutError('enable failed')
    node.readers['left'].motors[2].enable=fail
    assert not request(node,'both',True).success
    assert set(node.side_errors)==set(node.first_fault_timing)=={'left'}
    assert not any(m.calls for m in node.readers['right'].motors)

def test_stopped_with_fault_is_off_and_needs_reset(node):
    import time
    from rebot_vr_mock.hardware_hold import MotorFault
    prepare_reset(node)
    def stopped(ids,stamp,mode,allow_fault=False):
        if ids==[4] and not allow_fault:raise MotorFault(4,16)
        return {ids[0]:0}
    stopped.latest=lambda mid:dict(received=time.time(),mode=0,flags=16)
    stopped.close=lambda:None
    node.status_readers['left']=stopped
    result=request(node,'left',False)
    assert result.success and 'fault still latched' in result.message
    assert not node.off_unconfirmed and node.recovery.incident['side']=='left'
    assert not request(node,'left',True).success
    prepare_reset(node)
    assert reset_request(node,'left').success and not node.fault

@pytest.mark.parametrize('op',['off','reset'])
def test_missed_ack_queries_only_the_missing_motor_once(node,op):
    from rebot_vr_mock.rs_status import StatusTimeout
    prepare_reset(node)
    queries=[]
    def late(ids,stamp,mode,allow_fault=False):
        mid=ids[0]
        if not allow_fault:
            if mode==0 and mid==5:raise StatusTimeout('mock',{mid},0,{})
            if mode is None:queries.append(mid)
        return {mid:0}
    late.close=lambda:None
    node.status_readers['left']=late
    result=request(node,'left',False) if op=='off' else reset_request(node,'left')
    assert result.success and not node.fault
    assert queries==[5]
    expected='disable' if op=='off' else 'clear'
    assert all(m.calls==[(expected,)] for m in node.readers['left'].motors)

def test_unconfirmed_off_survives_restart_and_is_not_reported_as_off(node,tmp_path):
    import json
    prepare_reset(node)
    node.args.state_file=str(tmp_path/'state.json')
    def fail():raise TimeoutError('missing off')
    node.readers['left'].motors[4].disable=fail
    assert not request(node,'both',False).success
    state=json.loads((tmp_path/'state.json').read_text())
    assert state['off_unconfirmed']==['left'] and state['released_sides']==['right']
    node.off_unconfirmed.clear();node.released_sides.clear()
    node.load_control_state()
    assert node.off_unconfirmed=={'left'}
    assert not request(node,'both',True).success
    assert reset_request(node,'left').success
    assert not node.off_unconfirmed and not node.fault

def test_verified_release_retires_sessions_and_stale_targets(node):
    node.start_motors()
    node.resume_targets={'left':{},'right':{}}
    node.gravity_rearm.update(('left','right'))
    node.gravity_waiting['left']={'since':0}
    assert request(node,'both',False).success
    assert not node.sessions and not node.grippers and not node.resume_targets
    assert not node.gravity_rearm and not node.gravity_waiting
    assert node.manual_enable and node.hold_requested

def test_preflight_dropped_report_does_not_resend_reset(node):
    from rebot_vr_mock.rs_status import StatusTimeout
    prepare_reset(node)
    missing=[3]
    def stopped(ids,stamp,mode,allow_fault=False):
        if allow_fault and ids==missing:
            missing.clear()
            raise StatusTimeout('fake',{3},None,{})
        return {ids[0]:0}
    stopped.close=lambda:None
    node.status_readers['left']=stopped
    assert reset_request(node,'left').success and not missing
    assert all(m.calls==[('clear',)] for m in node.readers['left'].motors)

def test_fault_flag_in_running_mode_never_acknowledges_off(node):
    import time
    from rebot_vr_mock.hardware_hold import MotorFault
    prepare_reset(node)
    def running(ids,*args,**kwargs):
        if ids==[4]:raise MotorFault(4,16)
        return {ids[0]:0}
    running.latest=lambda mid:dict(received=time.time(),mode=2,flags=16)
    running.close=lambda:None
    node.status_readers['left']=running
    assert not request(node,'left',False).success
    assert node.off_unconfirmed=={'left'} and node.recovery.incident['motor_id']==4
    assert not request(node,'left',True).success

def test_reset_rejects_conflicting_post_clear_mode(node):
    prepare_reset(node)
    def changed(ids,stamp,mode,allow_fault=False):
        return {ids[0]:0 if allow_fault else 2}
    changed.close=lambda:None
    node.status_readers['left']=changed
    assert not reset_request(node,'left').success
    assert node.off_unconfirmed=={'left'} and node.fault
    assert not request(node,'left',True).success

def test_planning_on_uses_live_joints_fingers_and_gravity_without_saved_state(node):
    node.args.measured_start=True
    class Gravity:
        def submit(self,positions,stamp):
            self.stamp=stamp
            return True
        def poll(self):return ([.2]*12,self.stamp)
        def close(self):pass
    node.gravity_ipc=Gravity()
    for s,reader in node.readers.items():
        reader.q[0]=.13
        reader.q[6]=.3
        node.raw[s]=list(reader.q)
        node.status_readers[s]=lambda ids,*args,**kw:{i:2 for i in ids}
        node.status_readers[s].close=lambda:None
    result=request(node,'both',True)
    assert result.success,result.message
    for s,reader in node.readers.items():
        assert node.sessions[s].ack_target==reader.q[:6]
        assert node.sessions[s].ack_feedforward==[.2]*6
        assert node.grippers[s].ack_target==reader.q[6]
        assert not any(c[0] in ('enable','disable','clear') for m in reader.motors for c in m.calls)


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('ack',[False,True])
def test_measured_running_finger_not_persisted_before_control_ack(tmp_path,side,ack):
    """A type-2 mode observation does not acknowledge a new impedance command."""
    import json,time
    from rebot_vr_mock.hardware_hold import HoldSession
    from rebot_vr_mock.hardware_gripper import GripperSession
    from rebot_vr_mock.link_recovery import unchanged
    from test_hardware_hold import Reader
    from test_no_bulk_release import sink
    reader=Reader();reader.side=side
    def observe(ids,stamp,mode,**kwargs):
        if ids==[7] and mode==2 and not ack:
            raise TimeoutError("control acknowledgement missing")
        return {i:2 for i in ids}
    arm=HoldSession(reader,observe)
    arm.start(measured_support=lambda q:[.2]*6)
    finger=GripperSession(reader,observe)
    finger.start(from_measurement=True)
    n=NS(args=NS(state_file=str(tmp_path/'motor-control-state.json')),fault='',released_sides=set(),
         sessions={side:arm},grippers={side:finger},teaching={s:NS(engaged=False) for s in ('left','right')},
         raw={side:reader.read()},readers={side:reader},resume_targets={side:{'old':True}},
         gravity_enabled=True,fault_samples={})
    def saved():
        sink.MotorSink.save_hold_targets(n)
        sink.MotorSink.cache_fault_sample(n,side,reader.read(),time.monotonic(),NS(sec=10,nanosec=0))
        return json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    assert finger.target==reader.q[6] and reader.motors[6].calls==[]
    assert saved()=={} and not n.fault_samples and not unchanged(arm,finger)
    def tick_finger():
        finger.tick(reader.q[6],time.monotonic(),lambda _:None,velocity=0.)
    if ack:
        tick_finger()
        assert saved()[side]['gripper']['target']==[reader.q[6]]
        assert n.fault_samples[side][2]['gripper_ack_target']==reader.q[6]
        assert unchanged(arm,finger)
    else:
        with pytest.raises(TimeoutError,match='control acknowledgement missing'):tick_finger()
        assert saved()=={} and not n.fault_samples and not unchanged(arm,finger)
    assert reader.motors[6].calls==[('mit',(0.,0.,0.,finger.config.damping,0.))]
