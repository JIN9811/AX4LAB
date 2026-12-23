"""Final MIT angles through the production sink, with the CAN boundary faked."""
import time
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node, tick, assert_no_release
from test_release_hold import vr


@pytest.mark.parametrize('node,want',[
    ({'command_interpolation':'none','command_interpolation_duration_s':.04},.4),
    ({'command_interpolation':'linear','command_interpolation_duration_s':.04},.1),
    ({'command_interpolation':'quadratic','command_interpolation_duration_s':.04},.025),
],indirect=['node'])
def test_sink_interpolates_only_final_arm_targets(node,monkeypatch,want):
    n=node
    n.start_motors();clock=[time.monotonic()]
    right_hold=n.sessions['right'].target[:]
    monkeypatch.setattr(time,'monotonic',lambda:clock[0])
    vr(n,allowed=False,mode='HOLD')
    n.lease.reference({s:[.4,.1,.1,0.,0.,0.,.025] for s in ('left','right')},clock[0])
    vr(n,allowed=True);tick(n)
    clock[0]+=.01;tick(n)
    assert n.readers['left'].motors[0].calls[-1][1]==pytest.approx((want,0.,50.,3.,0.))
    assert n.sessions['right'].target==right_hold
    last=n.sessions['left'].target[:]
    # A normal release holds the actual last command, not the unfinished goal.
    vr(n,allowed=False);clock[0]+=.01;tick(n)
    assert n.sessions['left'].target==last
    assert_no_release(n)


@pytest.mark.parametrize('node',[
    {'command_interpolation':'linear','command_interpolation_duration_s':.04},
    {'command_interpolation':'quadratic','command_interpolation_duration_s':.04},
],indirect=True)
def test_expired_reference_discards_ramp_and_uses_existing_measured_hold(node,monkeypatch):
    n=node
    n.start_motors();clock=[time.monotonic()]
    monkeypatch.setattr(time,'monotonic',lambda:clock[0])
    vr(n,allowed=False,mode='HOLD')
    n.lease.reference({s:[.4,.1,.1,0.,0.,0.,.025] for s in ('left','right')},clock[0])
    vr(n,allowed=True);tick(n)
    n.readers['left'].q[0]=.06;n.lease.reference_time=clock[0]-.2
    clock[0]+=.01;tick(n)
    assert n.sessions['left'].target[0]==.06
    assert n.interpolators['left'].goal is None
    assert_no_release(n)


@pytest.mark.parametrize('node',[
    {'command_interpolation':'linear','command_interpolation_duration_s':1/30},
    {'command_interpolation':'quadratic','command_interpolation_duration_s':1/30},
],indirect=True)
def test_sink_keeps_moving_when_every_tick_has_a_new_goal(node,monkeypatch):
    n=node;n.start_motors();clock=[time.monotonic()]
    monkeypatch.setattr(time,'monotonic',lambda:clock[0])
    vr(n,allowed=False,mode='HOLD')
    for i in range(6):
        clock[0]+=1/30
        n.lease.reference({s:[i*.04,.1,.1,0.,0.,0.,.025] for s in ('left','right')},clock[0])
        vr(n,allowed=True);tick(n)
    assert n.sessions['left'].target[0]==pytest.approx(.16)
    assert n.readers['left'].motors[0].calls[-1][1]==pytest.approx((.16,0.,50.,3.,0.))
    assert_no_release(n)
