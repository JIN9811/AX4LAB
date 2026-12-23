"""Explicit teaching buttons use only the existing motor7 impedance loop."""
from rebot_vr_mock.gripper_width import open_position
from types import SimpleNamespace as NS
import pytest
from test_teaching_sink import node,ready,tick,advance,assert_no_release


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('active',[False,True])
def test_teaching_gripper_open_close_preserves_arms_and_other_gripper(node,monkeypatch,side,active):
    n=node;ready(n,monkeypatch);n.hold_requested=True
    if active:
        assert n.teach('both',NS(data=True),NS()).success
        tick(n);advance(n)
    arms={s:(list(n.sessions[s].target),tuple(n.sessions[s].gains),list(n.sessions[s].feedforward)) for s in n.sessions}
    other='right' if side=='left' else 'left';other_grip=n.grippers[other].target
    for opening,expected in ((True,open_position(side)),(False,0.)):
        previous=[len(m.calls) for r in n.readers.values() for m in r.motors]
        assert n.teach_finger(side,NS(data=opening),NS()).success
        assert [len(m.calls) for r in n.readers.values() for m in r.motors]==previous  # callback never writes CAN
        for _ in range(3):tick(n)
        assert n.grippers[side].target==expected
        assert n.grippers[side].ack_target==expected
        assert n.grippers[other].target==other_grip
        assert {s:(list(n.sessions[s].target),tuple(n.sessions[s].gains),list(n.sessions[s].feedforward)) for s in n.sessions}==arms
        assert n.hold_requested
    if active:
        assert not n.planning_finger(side,NS(data=True),NS()).success
        n.teach('both',NS(data=False),NS());tick(n);advance(n)
        assert n.grippers[side].target==0.
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
@pytest.mark.parametrize('bad',['fault','released','isolated','feedback','moving','allowed','transition','rearm','stale_idle','nonplanning'])
def test_teaching_gripper_rejects_without_changing_targets(node,monkeypatch,bad):
    n=node;ready(n,monkeypatch)
    if bad=='fault':n.fault='existing fault'
    elif bad=='released':n.released_sides.add('left')
    elif bad=='isolated':n.grippers['left'].isolated=True
    elif bad=='feedback':n.arm_last['left']-=1
    elif bad=='moving':n.tracking['right']=True
    elif bad=='allowed':n.lease.allowed['right']=True
    elif bad=='transition':n.teaching['left'].phase='EXITING'
    elif bad=='rearm':n.teaching_rearm=True
    elif bad=='stale_idle':n.lease.status_time-=2
    elif bad=='nonplanning':n.preserve_planning_support=False
    before={s:g.target for s,g in n.grippers.items()}
    result=n.teach_finger('left',NS(data=True),NS())
    assert not result.success and result.message
    assert {s:g.target for s,g in n.grippers.items()}==before
