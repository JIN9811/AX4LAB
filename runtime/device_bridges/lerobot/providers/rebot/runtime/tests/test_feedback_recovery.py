"""Late scheduling is distinct from stale hardware data; simulated CAN only."""
import time
import pytest
from test_no_bulk_release import node,assert_no_release


def test_late_idle_tick_with_fresh_reads_does_not_latch_whole_robot(node):
    n=node;n.start_motors()
    held={s:list(o.target) for s,o in n.sessions.items()}
    for g in n.grippers.values():g.impedance.previous=(g.target,.3,0.,time.monotonic()-.25)
    n.last=time.monotonic()-.25;n.tick()
    assert not n.fault and not n.hold_requested
    for side,session in n.sessions.items():
        assert session.target==held[side]
        assert n.grippers[side].ack_target is not None
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'command_interpolation':'linear','command_interpolation_duration_s':.04}],indirect=True)
def test_late_tick_does_not_catch_up_an_old_interpolation_segment(node,monkeypatch):
    from test_release_hold import vr
    n=node;n.start_motors();clock=[time.monotonic()]
    monkeypatch.setattr(time,'monotonic',lambda:clock[0])
    vr(n,allowed=False,mode='HOLD')
    goal={s:[.4,.1,.1,0.,0.,0.,.025] for s in ('left','right')}
    n.lease.reference(goal,clock[0]);vr(n,allowed=True)
    n.last=clock[0]-.01;n.tick()
    clock[0]+=.01;n.tick();held=n.sessions['left'].target[:]
    clock[0]+=.25;n.lease.reference(goal,clock[0]);vr(n,allowed=True);n.tick()
    assert n.sessions['left'].target==held and not n.fault
    clock[0]+=.01;n.lease.reference(goal,clock[0]);n.tick()
    assert n.sessions['left'].target==held
    clock[0]+=.01;n.tick()
    assert held[0]<n.sessions['left'].target[0]<goal['left'][0]
    assert_no_release(n)
