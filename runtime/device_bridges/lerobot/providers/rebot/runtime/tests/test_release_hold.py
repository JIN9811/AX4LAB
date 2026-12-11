import json
import time
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node, tick, assert_no_release
from rebot_vr_mock.side_identity import SIDE_SCHEMA


def vr(n, *, allowed, blocked=False, mode='TELEOP'):
    n.vr_status(NS(data=json.dumps(dict(backend='mock',side_schema=SIDE_SCHEMA,mode=mode,
        allowed={'left':allowed,'right':False},
        grips={'left':allowed,'right':False},
        blocked={'left':blocked,'right':False}))))


def tracking(n):
    n.start_motors()
    vr(n,allowed=False,mode='HOLD')
    n.lease.reference({s:[.2,.1,.1,.15,0.,0.,.025] for s in ('left','right')},time.monotonic())
    vr(n,allowed=True);tick(n)
    assert n.tracking['left']
    return list(n.sessions['left'].target)


def test_normal_button_release_preserves_last_sent_target_and_support_error(node):
    n=node;last=tracking(n)
    n.readers['left'].q[0]=.16
    vr(n,allowed=False);tick(n)
    assert n.sessions['left'].target==last
    assert n.readers['left'].motors[0].calls[-1][1]==(.2,0.,50.,3.,0.)
    n.readers['left'].q[0]=.15;tick(n)
    assert n.sessions['left'].target==last
    assert not n.tracking['left']
    assert_no_release(n)


@pytest.mark.parametrize('reason',['invalid_input','explicit_hold','stale_status','stale_reference','motor_fault'])
def test_non_release_stop_keeps_existing_measured_hold_policy(node,reason):
    n=node;tracking(n);n.readers['left'].q[0]=.16
    vr(n,allowed=False,blocked=reason=='invalid_input',mode='HOLD' if reason=='explicit_hold' else 'TELEOP')
    if reason=='stale_status':n.lease.status_time=time.monotonic()-1.
    if reason=='stale_reference':n.lease.reference_time=time.monotonic()-1.
    if reason=='motor_fault':n.record_fault(RuntimeError('test fault'))
    tick(n)
    assert n.sessions['left'].target[0]==.16
    assert_no_release(n)


def test_repeated_hold_after_enable_preserves_support_target(node):
    n=node;n.start_motors()
    arm=list(n.sessions['left'].target);finger=n.grippers['left'].target
    n.readers['left'].q[0]=arm[0]-.02
    n.readers['left'].q[6]=finger-.03
    for _ in range(3):
        n.hold(NS(),NS());tick(n)
        assert n.sessions['left'].target==arm
        assert n.grippers['left'].target==finger
    assert n.readers['left'].motors[0].calls[-1][1][0]==arm[0]
    assert_no_release(n)


def test_hold_while_tracking_captures_once_then_keeps_support(node):
    n=node;tracking(n)
    n.readers['left'].q[0]=.16
    n.hold(NS(),NS());tick(n)
    assert n.sessions['left'].target[0]==.16
    n.readers['left'].q[0]=.14
    n.hold(NS(),NS());tick(n)
    assert n.sessions['left'].target[0]==.16
    assert_no_release(n)
