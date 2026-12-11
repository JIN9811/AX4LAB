"""Existing motor owner with fake CAN: teaching never starts another writer."""
import time
import json
import threading
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node,tick,assert_no_release
from test_release_hold import vr


def ready(n,monkeypatch):
    monkeypatch.setattr(n,'count_publishers',lambda topic:1)
    n.start_motors()
    for s in ('left','right'):
        n.gravity.starts[s]=(time.monotonic()-2.,[0.]*6)
        n.gravity.update(s,[0.,3.,4.,0.,0.,0.],time.monotonic())
    vr(n,allowed=False,mode='HOLD');tick(n)


def advance(n):
    for s in ('left','right'):n.gravity.update(s,[0.,3.,4.,0.,0.,0.],time.monotonic())
    for t in n.teaching.values():
        if t.started is not None:t.started-=.6
    tick(n)


def strict_status(n,monkeypatch,tmp_path):
    """Read the actual report bytes sent to both the file and ROS boundary."""
    published=[];delivered=threading.Event()
    def publish(message):
        published.append(message.data);delivered.set()
    monkeypatch.setattr(n,'status_pub',NS(publish=publish))
    n.args.status_file=str(tmp_path/'status.json')
    n.report()
    assert delivered.wait(1),n.telemetry.snapshot()
    payload=(tmp_path/'status.json').read_text()
    assert payload==published[-1]
    def reject_constant(value):
        raise ValueError('Non-JSON number: '+value)
    return json.loads(payload,parse_constant=reject_constant)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_active_teaching_status_remains_strict_json_after_reference_invalidation(node,monkeypatch,tmp_path):
    n=node;ready(n,monkeypatch)
    assert n.teach('both',NS(data=True),NS()).success
    tick(n);advance(n)
    state=strict_status(n,monkeypatch,tmp_path)
    assert state['reference_age_ms'] is None
    assert state['controller_running'] is True
    assert state['teaching']['left']['phase']==state['teaching']['right']['phase']=='ACTIVE'


@pytest.mark.parametrize('reference_time',[float('-inf'),float('inf'),float('nan')])
def test_nonfinite_reference_age_is_null_in_strict_status_json(node,monkeypatch,tmp_path,reference_time):
    node.lease.reference_time=reference_time
    assert strict_status(node,monkeypatch,tmp_path)['reference_age_ms'] is None


def test_finite_reference_age_keeps_millisecond_value(node,monkeypatch,tmp_path):
    node.lease.reference_time=time.monotonic()-.025
    before=(time.monotonic()-node.lease.reference_time)*1000
    age=strict_status(node,monkeypatch,tmp_path)['reference_age_ms']
    after=(time.monotonic()-node.lease.reference_time)*1000
    assert before<=age<=after


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_teach_selected_arm_uses_measured_and_never_moves_other_arm_or_gripper(node,monkeypatch):
    n=node;ready(n,monkeypatch);right=list(n.sessions['right'].target);grip=n.grippers['left'].target
    assert n.teach('left',NS(data=True),NS()).success
    tick(n);advance(n)
    assert n.teaching['left'].phase=='ACTIVE'
    n.readers['left'].q[0]=.3;tick(n)
    assert n.teaching['left'].motion=='FOLLOW'
    # First push preserves the submitted support; compliance fades in over0.5s.
    n.teaching['left'].motion_started-=.6;tick(n)
    assert n.sessions['left'].target[0]==.3
    assert n.readers['left'].motors[0].calls[-1][1][2:4]==(8.,1.)
    assert n.sessions['right'].target==right and n.grippers['left'].target==grip
    vr(n,allowed=True);tick(n)  # stale/competing planning input cannot seize the robot
    assert n.hold_requested and n.sessions['left'].target[0]==.3
    assert n.teach('left',NS(data=False),NS()).success
    tick(n);advance(n)
    assert n.teaching['left'].phase=='HOLD' and n.sessions['left'].gains[0]==(50.,10.)
    assert not n.hold_requested and n.teaching_rearm
    vr(n,allowed=True);assert n.teaching_rearm and not n.lease.allowed['left']
    vr(n,allowed=False);assert not n.teaching_rearm
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
@pytest.mark.parametrize('bad',['gravity','moving','off','feedback','fault'])
def test_start_preflight_is_atomic_for_both_arms(node,monkeypatch,bad):
    n=node;ready(n,monkeypatch)
    if bad=='gravity':n.gravity.samples.clear()
    elif bad=='moving':n.tracking['right']=True
    elif bad=='off':n.released_sides.add('right')
    elif bad=='feedback':n.arm_last['right']-=1
    elif bad=='fault':n.fault='existing fault'
    counts=[len(m.calls) for r in n.readers.values() for m in r.motors]
    res=n.teach('both',NS(data=True),NS());assert not res.success
    assert not any(t.engaged for t in n.teaching.values())
    assert [len(m.calls) for r in n.readers.values() for m in r.motors]==counts


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_gravity_loss_exits_teaching_retaining_support_without_disable(node,monkeypatch):
    n=node;ready(n,monkeypatch);n.teach('left',NS(data=True),NS());tick(n);advance(n)
    n.gravity.samples.clear();tick(n)
    assert not n.fault and n.teaching['left'].phase=='EXITING'
    tick(n);advance(n)
    assert n.teaching['left'].phase=='HOLD' and n.teaching_rearm
    assert n.sessions['left'].feedforward==[0.,3.,4.,0.,0.,0.]
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_closing_teaching_restores_hold_without_enable_disable_or_reset(node,monkeypatch):
    n=node;ready(n,monkeypatch);n.teach('left',NS(data=True),NS());tick(n);advance(n)
    n.readers['left'].q[0]=.2;tick(n);n.close()
    assert n.teaching['left'].phase=='HOLD'
    assert n.readers['left'].motors[0].calls[-1][1][2:4]==(50.,10.)
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_teaching_invalidates_resume_before_compliant_commands(node,monkeypatch,tmp_path):
    import json
    n=node;ready(n,monkeypatch);n.args.state_file=str(tmp_path/'motor-control-state.json')
    n.save_hold_targets()
    saved=tmp_path/'motor-hold-targets.json'
    assert 'left' in json.loads(saved.read_text())['arms']
    assert n.teach('left',NS(data=True),NS()).success
    assert 'left' not in json.loads(saved.read_text())['arms']
    assert 'right' in json.loads(saved.read_text())['arms']


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_failed_teaching_shutdown_cannot_save_low_gain_ack_as_normal_hold(node,monkeypatch,tmp_path):
    import json
    n=node;ready(n,monkeypatch);n.args.state_file=str(tmp_path/'motor-control-state.json')
    n.teach('left',NS(data=True),NS());tick(n);advance(n)
    def fail(*args):raise OSError('CAN transmit failed')
    n.readers['left'].motors[2].send_mit=fail
    n.close()
    assert n.teaching['left'].engaged
    assert 'left' not in json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_explicit_hold_during_teaching_stays_latched(node,monkeypatch):
    n=node;ready(n,monkeypatch);n.teach('both',NS(data=True),NS());tick(n);advance(n)
    n.hold(None,NS());tick(n);advance(n)
    assert not n.teaching_busy() and n.hold_requested
    assert_no_release(n)
