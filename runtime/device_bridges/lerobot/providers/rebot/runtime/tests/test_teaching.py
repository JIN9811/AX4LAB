"""Hand teaching support continuity, without ROS or physical motor traffic."""
from types import SimpleNamespace as NS
import pytest
from rebot_vr_mock.teaching import TeachingControl


def session():
    return NS(gains=((50.,10.),(150.,15.)) + ((50.,4.),)*4,
              target=[.2]*6, feedforward=[3.]*6, velocity_target=[0.]*6,
              hold_pending=False)


def torque(s,q):
    return [kp*(t-p)+ff for (kp,kd),t,p,ff in zip(s.gains,s.target,q,s.feedforward)]


def test_start_is_continuous_and_locks_with_the_existing_load_support():
    s=session(); q=[.1]*6; old=torque(s,q); gains=s.gains
    mode=TeachingControl(); mode.begin(s)
    s.target=mode.step(s,q,10.)
    assert torque(s,q)==pytest.approx(old)
    assert s.gains==gains
    s.feedforward=[4.]*6
    s.target=mode.step(s,q,10.25)
    assert s.gains==gains
    s.feedforward=[5.]*6;s.target=mode.step(s,q,10.5)
    assert mode.phase=='ENTERING'
    mode.acknowledge()
    assert mode.phase=='ACTIVE'
    assert s.target==pytest.approx([.2]*6) and s.gains==gains and s.feedforward==[5.]*6
    q=[.1001]*6;s.target=mode.step(s,q,10.51)
    assert mode.status()['motion']=='LOCKED'
    assert all(t>.1999 for t in s.target)


def test_end_preserves_support_and_restores_original_gains_without_rebasing_every_tick():
    s=session(); gains=s.gains; mode=TeachingControl();mode.begin(s)
    s.target=mode.step(s,[.1]*6,10.);s.target=mode.step(s,[.1]*6,10.5)
    q=[.11]*6; before=torque(s,q);mode.request_stop('user')
    s.target=mode.step(s,q,11.)
    assert torque(s,q)==pytest.approx(before)
    s.target=mode.step(s,q,11.5)
    mode.acknowledge()
    assert mode.phase=='HOLD' and s.gains==gains
    assert torque(s,q)==pytest.approx(before)
    assert s.velocity_target==[0.]*6


def test_exit_during_enter_retains_current_support():
    s=session(); mode=TeachingControl();mode.begin(s)
    q=[.1]*6;s.target=mode.step(s,q,1.);s.target=mode.step(s,q,1.25)
    before=torque(s,q); mode.finish(s,q)
    mode.acknowledge()
    assert mode.phase=='HOLD' and s.gains[0]==(50.,10.)
    assert torque(s,q)==pytest.approx(before)


def test_repeated_start_and_stop_are_idempotent():
    s=session();mode=TeachingControl();mode.begin(s);mode.begin(s)
    s.target=mode.step(s,[.1]*6,0.);s.target=mode.step(s,[.1]*6,.5)
    mode.request_stop();s.target=mode.step(s,[.1]*6,1.)
    mode.request_stop();s.target=mode.step(s,[.1]*6,1.5)
    mode.acknowledge()
    assert mode.phase=='HOLD' and s.gains[1]==(150.,15.)


def test_invalid_feedback_never_changes_gains():
    s=session();mode=TeachingControl();mode.begin(s);old=s.gains
    with pytest.raises(ValueError):mode.step(s,[float('nan')]*6,10.)
    assert s.gains==old
