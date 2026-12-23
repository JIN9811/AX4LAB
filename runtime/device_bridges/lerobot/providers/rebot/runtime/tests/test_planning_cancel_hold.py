"""Only explicit planning cancellation rebases; all motors are simulated."""
import json
import time
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node, tick, assert_no_release
from test_release_hold import vr
from rebot_vr_mock.side_identity import SIDE_SCHEMA


def cancel_message(side='left', identifier='cancel-1'):
    allowed={'left':False,'right':False}
    return NS(data=json.dumps(dict(backend='mock',side_schema=SIDE_SCHEMA,mode='TELEOP',
        allowed=allowed,grips=allowed,blocked=allowed,planning_cancel_ids={side:identifier})))


def moving(n):
    for r in n.readers.values():r.q=[.1,.1,.1,0.,0.,0.,.3]
    n.start_motors()
    for side in ('left','right'):
        n.sessions[side].target=[.3,.2,.2,0.,0.,0.]
        n.sessions[side].feedforward=[1.,2.,3.,0.,0.,0.]
    vr(n,allowed=False,mode='HOLD')
    n.lease.reference({s:[.4,.3,.3,0.,0.,0.,.025] for s in ('left','right')},time.monotonic())
    vr(n,allowed=True);tick(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True}],indirect=True)
def test_cancel_rebases_only_canceled_arm_once_preserving_gains_ff_and_existing_gripper_hold(node):
    n=node;moving(n)
    right=list(n.sessions['right'].target)
    n.readers['left'].q[:6]=[.12,.13,.14,0.,0.,0.]
    n.vr_status(cancel_message());tick(n)
    assert n.sessions['left'].target==[.12,.13,.14,0.,0.,0.]
    assert n.readers['left'].motors[1].calls[-1][1]==pytest.approx((.13,0.,150.,15.,2.))
    assert n.sessions['right'].target==right
    assert n.grippers['left'].target==.3  # Existing gripper release holds measured opening.
    n.readers['left'].q[1]=.11
    for _ in range(3):n.vr_status(cancel_message());tick(n)
    assert n.sessions['left'].target[1]==.13
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True}],indirect=True)
def test_completion_without_cancel_preserves_last_target(node):
    n=node;moving(n);target=list(n.sessions['left'].target)
    vr(n,allowed=False);tick(n)
    assert n.sessions['left'].target==target
    assert n.grippers['left'].target==.3
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True}],indirect=True)
def test_fault_does_not_rebase_on_cancel(node):
    n=node;moving(n);target=list(n.sessions['left'].target)
    n.record_fault(RuntimeError('existing fault'))
    n.vr_status(cancel_message());tick(n)
    assert n.sessions['left'].target==target
    assert_no_release(n)


def test_vr_does_not_consume_planning_cancel(node):
    n=node;moving(n);target=list(n.sessions['left'].target)
    n.vr_status(cancel_message());tick(n)
    assert n.sessions['left'].target==target
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True}],indirect=True)
@pytest.mark.parametrize('reason',['fault_after_cancel','stale_status','invalid_status'])
def test_cancel_does_not_rebase_without_valid_control_state(node,reason):
    n=node;moving(n);target=list(n.sessions['left'].target)
    n.vr_status(cancel_message())
    if reason=='fault_after_cancel':n.record_fault(RuntimeError('feedback failed'))
    elif reason=='stale_status':n.lease.status_time=time.monotonic()-1.
    else:n.vr_status(NS(data='{}'))
    tick(n)
    assert n.sessions['left'].target==target
    assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True}],indirect=True)
def test_right_cancel_does_not_rebase_left(node):
    n=node;moving(n);left=list(n.sessions['left'].target)
    n.tracking['right']=True
    n.vr_status(cancel_message('right'));tick(n)
    assert n.sessions['right'].target==[.1,.1,.1,0.,0.,0.]
    assert n.sessions['left'].target==left
    assert_no_release(n)
