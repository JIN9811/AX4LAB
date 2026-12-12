import math
import pytest
from rebot_vr_mock.hardware_hold import HoldSession

def stopped_status(ids,*args,**kwargs):return {mid:0 for mid in ids}

class Motor:
    def __init__(self): self.calls=[]
    def robstride_get_param_i8(self,*args):return 0
    def send_mit(self,*args):self.calls.append(('mit',args))
    def robstride_set_active_report(self,enabled):pass
    def enable(self):self.calls.append(('enable',))
    def disable(self):self.calls.append(('disable',))

class Reader:
    def __init__(self):self.motors=[Motor() for _ in range(7)];self.q=[0.,.01,-.0009,0.,0.,0.,.3]
    def read(self):return self.q.copy()

def test_hold_uses_measured_position_never_zero_or_gripper():
    r=Reader();r.q[0]=.2;s=HoldSession(r,stopped_status)
    s.start();s.tick(.01);s.stop()
    assert s.target==r.q[:6]
    assert r.motors[0].calls[-1][1]==(.2,0.,50.,3.,0.)
    assert r.motors[1].calls[-1][1]==(.01,0.,150.,10.,0.)
    assert r.motors[3].calls[-1][1]==(0.,0.,50.,5.,0.)
    assert r.motors[4].calls[-1][1]==(0.,0.,50.,4.,0.)
    assert not any(c[0]=='disable' for m in r.motors for c in m.calls)
    assert r.motors[6].calls==[]

def test_tracking_gap_does_not_abort_or_change_requested_target():
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    target=[.3,.2,.1,0.,0.,0.]
    s.tick(.01,target_provider=lambda *args:target)
    assert s.target==target
    assert [m.calls[-1][1][0] for m in r.motors[:6]]==target
    assert r.motors[6].calls==[]
    s.stop()


def test_late_callback_with_fresh_feedback_refreshes_support_without_new_goal(monkeypatch):
    import rebot_vr_mock.hardware_hold as module
    clock=[10.];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    held=list(s.target);s.feedforward=[0.,1.,2.,0.,0.,0.]
    s.velocity_target=[.2]*6
    clock[0]=10.2
    s.tick(.2,lambda *a:pytest.fail('late callback must not advance target'),feedback=(r.q,10.19))
    for i,m in enumerate(r.motors[:6]):
        assert m.calls[-1]==('mit',(held[i],0.,*s.gains[i],s.feedforward[i]))
    goal=[q+.01 for q in held]
    clock[0]=10.21;s.tick(.01,lambda *a:goal,feedback=(r.q,10.20))
    assert s.target==goal


def test_old_feedback_is_still_rejected_before_commands(monkeypatch):
    import rebot_vr_mock.hardware_hold as module
    clock=[10.];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    counts=[len(m.calls) for m in r.motors]
    clock[0]=10.2
    with pytest.raises(RuntimeError):s.tick(.2,feedback=(r.q,10.))
    assert [len(m.calls) for m in r.motors]==counts

@pytest.mark.parametrize('bad',[math.nan,math.inf,-math.inf])
@pytest.mark.parametrize('source',['feedback','target'])
def test_nonfinite_angles_abort_before_motor_commands(bad,source):
    r=Reader();s=HoldSession(r,stopped_status);s.start();n=len(r.motors[0].calls)
    if source=='feedback':r.q[0]=bad
    else:s.target[0]=bad
    with pytest.raises(RuntimeError):s.tick(.01)
    assert len(r.motors[0].calls)==n
    s.stop()

def test_partial_enable_failure_never_releases_previously_enabled_motors():
    r=Reader()
    def fail():raise RuntimeError('enable acknowledgement missing')
    r.motors[2].enable=fail
    s=HoldSession(r,stopped_status)
    with pytest.raises(RuntimeError):s.start()
    s.stop()
    assert not any(c[0]=='disable' for m in r.motors for c in m.calls)
    assert r.motors[3].calls==[]


def test_delayed_enable_aborts_before_full_gain(monkeypatch):
    import rebot_vr_mock.hardware_hold as module
    clock=[10.]
    monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader()
    def delay():clock[0]+=.11
    r.motors[0].enable=delay;s=HoldSession(r,stopped_status)
    with pytest.raises(RuntimeError):s.start()
    assert not any(c[0]=='mit' and c[1][2]>0 for c in r.motors[0].calls)
    s.stop()


def test_enable_drift_aborts_before_full_gain():
    r=Reader()
    def drift():r.q[0]=.2
    r.motors[0].enable=drift;s=HoldSession(r,stopped_status)
    with pytest.raises(RuntimeError):s.start()
    assert not any(c[0]=='mit' and c[1][2]>0 for c in r.motors[0].calls)
    s.stop()


def test_status_filters_precommand_and_wrong_mode():
    from rebot_vr_mock.hardware_hold import status_matches
    running=(2<<24)|(2<<22)|(1<<8)|0xfd
    stopped=(2<<24)|(1<<8)|0xfd
    assert status_matches(running,10.02,10.,10.03,2)==1
    assert status_matches(running,9.99,10.,10.03,2) is None
    assert status_matches(stopped,10.02,10.,10.03,2) is None
    assert status_matches(running,10.02,10.,10.03,0) is None
    assert status_matches(stopped,10.02,10.,10.03,0)==1
    with pytest.raises(RuntimeError):status_matches(running|(1<<16),10.02,10.,10.03,2)


def test_goal_lease_is_checked_after_feedback_read(monkeypatch):
    import rebot_vr_mock.hardware_hold as module
    from rebot_vr_mock.hardware_vr_gate import HardwareVRGate
    clock=[10.];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    g=HardwareVRGate();g.feedback(r.q[:6],10.);g.input(False,True,10.,10.);g.enable(10.)
    g.input(True,True,10.01,10.01);g.ik((.02,.01,.01,0.,0.,0.),10.19)
    clock[0]=10.19
    def slow_read():clock[0]+=.09;return r.q.copy()
    r.read=slow_read
    def after_read(q,acquired,now):
        g.feedback(q[:6],acquired)
        return g.goal(now) or q[:6]
    s.tick(.01,target_provider=after_read)
    assert s.target==r.q[:6]
    assert r.motors[0].calls[-1][1][0]==0.
    s.stop()


def test_stop_requests_continuing_fixed_position_hold():
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    s.stop();r.q[0]=.03;s.tick(.01)
    assert s.target[0]==.03
    r.q[0]=.04;s.tick(.01)
    assert s.target[0]==.03
    assert len(s.touched)==6
    assert not any(c[0]=='disable' for m in r.motors for c in m.calls)


def test_motor_fault_excludes_only_faulted_motor_and_keeps_other_hold_commands():
    from rebot_vr_mock.hardware_hold import MotorFault
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    def fault(*args):raise MotorFault(2,16)
    s.fresh_status=fault
    with pytest.raises(MotorFault):s.tick(.01)
    count=len(r.motors[1].calls)
    s.stop();s.fresh_status=lambda ids,*args:None
    s.tick(.01)
    assert len(r.motors[1].calls)==count
    assert r.motors[0].calls[-1][0]=='mit'
    assert not any(c[0]=='disable' for m in r.motors for c in m.calls)


def test_running_arm_never_gets_zero_gain_or_enable():
    r=Reader();s=HoldSession(r,lambda ids,*args:{i:2 for i in ids})
    s.resume={'target':r.q[:6],'measured':r.q[:6]}
    s.start();s.tick(.01)
    from rebot_vr_mock.hardware_hold import GAINS
    for i,motor in enumerate(r.motors[:6]):
        assert not any(c[0]=='enable' for c in motor.calls)
        # Configured Kd may be zero; reconnect must retain the supporting Kp.
        assert all(c[1][2]>0 and c[1][2:4]==GAINS[i] for c in motor.calls if c[0]=='mit')


def test_motor_fault_preserves_loaded_targets_of_healthy_joints():
    from rebot_vr_mock.hardware_hold import MotorFault
    r=Reader();s=HoldSession(r,stopped_status);s.start()
    target=[.2,.3,.4,.1,.1,.1]
    support=[1.,-7.5,5.,1.,-.4,0.]
    s.feedforward=support.copy()
    s.tick(.01,target_provider=lambda *args:target)
    # Real feedback differs from a supporting target even while stationary.
    r.q[:6]=[q-.03 for q in target]
    def fault(*args):raise MotorFault(2,18)
    s.fresh_status=fault
    with pytest.raises(MotorFault):s.tick(.01)
    counts=[len(m.calls) for m in r.motors]
    s.fresh_status=lambda *args:None
    s.tick(.01)
    assert s.target==target
    for i,motor in enumerate(r.motors[:6]):
        if i==1:
            assert len(motor.calls)==counts[i]
        else:
            assert motor.calls[-1]==('mit',(target[i],0.,*s.gains[i],support[i]))
    assert not any(call[0]=='disable' for motor in r.motors for call in motor.calls)


def test_unknown_run_state_causes_no_motor_commands():
    r=Reader();s=HoldSession(r,lambda *args:None)
    with pytest.raises(RuntimeError):s.start()
    assert all(not m.calls for m in r.motors)


def test_mixed_run_state_enables_only_stopped_motors():
    r=Reader();s=HoldSession(r,lambda ids,*args:{i:2 if i%2 else 0 for i in ids})
    s.resume={'target':r.q[:6],'measured':r.q[:6]}
    s.start()
    for i,m in enumerate(r.motors[:6],1):
        assert any(c[0]=='enable' for c in m.calls)==(i%2==0)
        if i%2:assert all(c[1][2]>0 for c in m.calls if c[0]=='mit')


@pytest.mark.parametrize('reply',[None,{}, {1:1}, {1:3}])
def test_mode_probe_never_guesses_and_restores_reporting(reply):
    from rebot_vr_mock.hardware_hold import read_running_modes
    m=Motor();reports=[];m.robstride_set_active_report=reports.append
    with pytest.raises(RuntimeError):read_running_modes([(1,m)],lambda *args:reply)
    assert reports==[True,False] and not m.calls


def test_mode_probe_timeout_does_not_write_control_commands():
    from rebot_vr_mock.hardware_hold import read_running_modes
    m=Motor();reports=[];m.robstride_set_active_report=reports.append
    def timeout(*args):raise TimeoutError('no fresh status')
    with pytest.raises(TimeoutError):read_running_modes([(1,m)],timeout)
    assert reports==[True,False] and not m.calls


def test_running_reconnect_preserves_previous_support_error():
    r=Reader();s=HoldSession(r,lambda ids,*args:{i:2 for i in ids})
    previous=list(r.q[:6]);previous[1]+=.04
    s.resume={'target':previous,'measured':list(r.q[:6])}
    s.start()
    assert s.target==previous
    assert r.motors[1].calls[-1][1][0]==previous[1]


def test_running_reconnect_without_known_target_does_not_write():
    r=Reader();s=HoldSession(r,lambda ids,*args:{i:2 for i in ids})
    with pytest.raises(RuntimeError,match='previous HOLD'):s.start()
    assert not any(m.calls for m in r.motors)


def test_running_reconnect_rejects_moved_pose_without_writes():
    r=Reader();s=HoldSession(r,lambda ids,*args:{i:2 for i in ids})
    s.resume={'target':r.q[:6],'measured':r.q[:6]};r.q[1]+=.1
    with pytest.raises(RuntimeError,match='moved'):s.start()
    assert not any(m.calls for m in r.motors)


def test_per_arm_s1_damping_does_not_modify_other_arm_or_joints():
    from rebot_vr_mock.hardware_hold import GAINS
    left=HoldSession(Reader(),stopped_status)
    right=HoldSession(Reader(),stopped_status)
    right.gains=((GAINS[0][0],10.),)+GAINS[1:]
    for session in (left,right):
        session.start();session.tick(.01);session.hold_velocity()
    assert left.reader.motors[0].calls[-1][1][2:4]==(50.,3.)
    assert right.reader.motors[0].calls[-1][1][2:4]==(50.,10.)
    for i in range(1,6):
        assert right.reader.motors[i].calls[-1][1][2:4]==GAINS[i]
    assert GAINS[0]==(50.,3.)
