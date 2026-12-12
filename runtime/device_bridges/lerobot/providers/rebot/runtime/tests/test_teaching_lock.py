"""Support and stationary lock checks; velocity is not a hand-release sensor."""
from types import SimpleNamespace as NS
import math
import pytest
from rebot_vr_mock.teaching import TeachingControl


def start(residual=0.):
    q=[.1,.6,.3,-.1,.05,.02]
    s=NS(gains=((50.,10.),(150.,15.),(150.,10.),(50.,5.),(50.,4.),(50.,4.)),
         target=q.copy(),feedforward=[0.,3.,4.,0.,0.,0.],velocity_target=[0.]*6,hold_pending=False)
    s.target[1]+=residual/s.gains[1][0]
    m=TeachingControl();m.begin(s)
    for i in range(26):
        s.target=m.step(s,q,i*.02);m.acknowledge()
    assert m.phase=='ACTIVE'
    return m,s,q,.5


def position_torque(s,q):
    return [kp*(t-p) for (kp,_),t,p in zip(s.gains,s.target,q)]


def test_enter_retains_existing_load_support_instead_of_tapering_it_to_zero():
    m,s,q,t=start(.6)
    assert position_torque(s,q)[1]==pytest.approx(.6)


def test_slow_drift_is_opposed_not_accepted_as_new_goal():
    m,s,q,t=start();original=q.copy()
    for i in range(1,101):
        q[1]=original[1]-.0001*i
        s.target=m.step(s,q,t+.02*i)
    assert s.target[1]>=original[1]
    assert position_torque(s,q)[1]>.075


def test_hand_motion_follows_then_stops_rebasing_when_quiet():
    m,s,q,t=start()
    for i in range(1,36):
        q[1]+=.004;s.target=m.step(s,q,t+.02*i)
    assert m.status()['motion']=='FOLLOW'
    assert s.target==pytest.approx(q)
    for i in range(36,86):s.target=m.step(s,q,t+.02*i)
    assert m.status()['motion']=='LOCKED'
    held=q.copy();q[1]-=.0001
    s.target=m.step(s,q,t+1.72)
    assert s.target[1]>=held[1]


def test_locked_integral_is_bounded_and_does_not_integrate_support_offset():
    m,s,q,t=start(.6)
    for i in range(1,101):s.target=m.step(s,q,t+.02*i)
    assert position_torque(s,q)[1]==pytest.approx(.6)  # no self-windup from encoded bias
    origin=q.copy()
    for i in range(101,3101):
        q[1]=origin[1]-.01*(1-math.exp(-(i-100)*.02))
        s.target=m.step(s,q,t+.02*i)
    assert m.status()['motion']=='LOCKED'
    assert 0<max(m.status()['integral_nm'])<=.3
    assert position_torque(s,q)[1]<=.6+150*.01+.3+1e-6


def test_feedback_gap_does_not_look_like_a_push_or_integrate_unobserved_time():
    m,s,q,t=start();before=s.target.copy()
    q[1]-=.03;s.target=m.step(s,q,t+.5)
    assert s.target==pytest.approx(before)
    assert m.status()['motion']=='LOCKED'
    assert m.status()['integral_nm']==[0.]*6


def test_single_joint_loaded_plant_does_not_sag_after_entering():
    m,s,q,t=start(.6);origin=q[1];velocity=0.
    # Synthetic constant residual load, not a calibrated model of the real arm.
    for i in range(1,151):
        s.target=m.step(s,q,t+i*.02)
        error=position_torque(s,q)[1]-.6
        velocity+=(error-(s.gains[1][1]+.2)*velocity)/.2*.02
        q[1]+=velocity*.02
    assert abs(q[1]-origin)<.002
    assert m.status()['motion']=='LOCKED'


def test_follow_preserves_existing_support_bias_without_a_torque_step():
    m,s,q,t=start(.6)
    for i in range(1,36):
        q[1]+=.004;s.target=m.step(s,q,t+.02*i)
    assert m.status()['motion']=='FOLLOW'
    assert position_torque(s,q)[1]==pytest.approx(.6)


def test_first_push_and_relock_keep_the_submitted_position_support_continuous():
    m,s,q,t=start(.6)
    q[1]+=.004;before=position_torque(s,q)
    s.target=m.step(s,q,t+.02)
    assert m.status()['motion']=='FOLLOW'
    assert position_torque(s,q)==pytest.approx(before)
    for i in range(2,36):
        q[1]+=.004;s.target=m.step(s,q,t+.02*i)
    assert s.gains==((8.,1.),)*6
    last='FOLLOW'
    for i in range(36,100):
        before=position_torque(s,q);s.target=m.step(s,q,t+.02*i)
        if last=='FOLLOW' and m.motion=='LOCKED':
            assert position_torque(s,q)==pytest.approx(before)
            assert m.status()['lock_ready'] is False
        last=m.motion
    assert s.gains[1]==(150.,15.)
    assert m.status()['lock_ready'] is True


@pytest.mark.parametrize('extra_load',[-.6,-.2,.2,.6])
def test_residual_load_change_while_locked_never_releases_itself(extra_load):
    m,s,q,t=start(.6);origin=q[1];velocity=0.
    for i in range(1,151):
        s.target=m.step(s,q,t+i*.02)
        error=position_torque(s,q)[1]-(.6+extra_load)
        velocity+=(error-(s.gains[1][1]+.2)*velocity)/.2*.02
        q[1]+=velocity*.02
        assert m.status()['motion']=='LOCKED'
    assert abs(q[1]-origin)<math.radians(.5)


@pytest.mark.parametrize('extra_load',[-.6,-.2,.2,.6])
def test_stop_and_wait_before_release_holds_new_pose_despite_changed_load(extra_load):
    m,s,q,t=start(.6)
    for i in range(1,36):
        q[1]+=.004;s.target=m.step(s,q,t+.02*i)
    assert m.motion=='FOLLOW'
    # The operator stops and supports the new pose through relock/gain ramp.
    # Releasing while still FOLLOW is deliberately NOT equivalent to this.
    for i in range(36,86):s.target=m.step(s,q,t+.02*i)
    assert m.motion=='LOCKED'
    assert s.gains==m.original
    origin=q[1];velocity=0.
    for i in range(86,236):
        s.target=m.step(s,q,t+i*.02)
        error=position_torque(s,q)[1]-(.6+extra_load)
        velocity+=(error-(s.gains[1][1]+.2)*velocity)/.2*.02
        q[1]+=velocity*.02
        assert m.motion=='LOCKED'
    assert abs(q[1]-origin)<math.radians(.5)
