"""Exercise the post-transfer state, with real owner ticks but no hardware."""
import pytest
from test_retained_read_gap import start, retained, missing, gap
from test_link_recovery import tick, node, assert_no_release
from test_position_evidence import CallError, failed_read
from rebot_vr_mock.hardware_observation import POSITION_TIMEOUT


def idle(n, fingers):
    n.hold_requested = False
    if fingers:
        n.planning_gripper_targets = {side: g.ack_target for side,g in n.grippers.items()}
    tick(n)
    assert not n.hold_requested and not any(n.lease.allowed.values())
    assert not n.fault and not any(n.tracking.values())


@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('fingers', [False,True])
@pytest.mark.parametrize('incident', ['missing','position','both'])
def test_stationary_owner_before_hold_request(node,tmp_path,side,fingers,incident):
    n=start(node,tmp_path)
    idle(n, fingers)
    current=retained(n)
    if incident in ('missing','both'):
        missing(n,side)
    if incident in ('position','both'):
        gap(n,side)
    assert n.hold_requested and n.fault
    assert n.first_fault_timing[side]['at_fault']['hold_requested'] is False
    for i in (1,2):
        tick(n)
        assert n.fault and n.link.streak==i and retained(n)==current
    tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    assert n.link.history['samples']==3
    assert retained(n)==current and not any(n.tracking.values())
    assert_no_release(n)


@pytest.mark.parametrize('problem', ['lease','moved','mode','peer','untyped','other','changed','invalid'])
def test_inconsistent_silent_or_moving_owner_never_recovers(node,tmp_path,problem):
    n=start(node,tmp_path)
    idle(n,False)
    if problem=='lease': n.lease.allowed['left']=True
    if problem=='moved': n.readers['left'].q[0]+=.03
    if problem=='changed': n.sessions['left'].target[1]+=.02
    if problem=='untyped':
        gap(n,error=RuntimeError(POSITION_TIMEOUT))
    elif problem=='peer':
        q=n.readers['left'].q.copy()
        q[4]+=.02
        gap(n,error=failed_read({3: CallError(POSITION_TIMEOUT)},q))
    elif problem=='invalid':
        gap(n,error=failed_read({3: CallError(POSITION_TIMEOUT),4:ValueError('bad')}))
    else:
        missing(n)
    if problem=='mode': n.status_readers['right'].flags=2
    if problem=='other': n.record_fault(ValueError('invalid sample'),'left')
    n.lease.allowed['left']=False
    for _ in range(5):tick(n)
    assert n.fault and n.hold_requested and not n.link.history
    assert_no_release(n)


@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('diff', [.002, .05])
def test_measured_finger_hold_after_transfer(node,tmp_path,side,diff):
    n=start(node,tmp_path)
    n.hold_requested=False
    n.planning_gripper_targets={s:g.ack_target for s,g in n.grippers.items()}
    n.readers[side].q[-1]+=diff
    n.readers[side].native_gripper_position = n.readers[side].q[-1]
    tick(n)
    prior=retained(n)
    missing(n,side)
    for _ in range(4):tick(n)
    if diff > .01:
        assert n.fault and not n.link.history
    else:
        assert not n.fault and n.hold_requested
        assert n.grippers[side].ack_target == n.readers[side].q[-1]
        assert side not in n.planning_gripper_targets
        assert retained(n)[side][:3] == prior[side][:3]
    assert_no_release(n)


def test_distinct_gaps_in_retained_post_transfer_session(node,tmp_path):
    # The second register failure can occur long after the first ACK outage.
    from test_release_hold import vr
    n=start(node,tmp_path)
    vr(n,allowed=False,mode='HOLD')
    vr(n,allowed=False)
    tick(n)
    assert not n.hold_requested
    previous=retained(n)
    missing(n)
    for _ in range(3):tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    vr(n,allowed=False,mode='HOLD')
    for _ in range(72):tick(n)
    assert not n.recovery_rearm and not n.fault
    gap(n,error=failed_read({1:CallError(POSITION_TIMEOUT)},n.readers['left'].q))
    for _ in range(3):tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    assert retained(n)==previous and n.link.history['samples']==3
    assert n.link.history['first_fault_timing']['left']['read_failures'][0]['motor_id']==1
    assert_no_release(n)


@pytest.mark.parametrize('retry', [False, True])
def test_multi_timeout_keeps_power_and_requires_new_hold_acks(node,tmp_path,retry):
    from types import SimpleNamespace
    n = start(node,tmp_path)
    idle(n,True)
    before = retained(n)
    frame,when,identity,anchor = n.link.last_idle
    n.link.last_idle = (frame,when-3.89,identity,anchor)
    def timeout():
        return failed_read({i:CallError(POSITION_TIMEOUT) for i in (1,2,3,4,7)},n.readers['left'].q)
    n.stopped_preflight = lambda *a: pytest.fail('Hardware reset called')
    gap(n,error=timeout())
    if retry:
        gap(n,error=timeout())
        tick(n)
        assert n.fault and n.reset_errors('both',None,SimpleNamespace()).success
    for i in (1,2):
        tick(n)
        assert n.fault and n.link.streak==i
    tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    assert retained(n)==before and not any(n.tracking.values())
    assert_no_release(n)


@pytest.mark.parametrize('side',['left','right'])
def test_reset_after_status_loss_and_full_read_queue_retains_both_arms(node,tmp_path,side):
    from types import SimpleNamespace
    from rebot_vr_mock.link_recovery import feedback_gap
    from rebot_vr_mock.rs_status import StatusTimeout
    n=start(node,tmp_path)
    idle(n,True)
    before=retained(n)
    n.stopped_preflight=lambda *_:pytest.fail('Hardware reset called')
    msg='robstride_get_param_f32_host_id failed: socketcan write failed: No buffer space available (os error 105)'
    missing(n,side,StatusTimeout(n.channels[side],set(range(1,7)),2,{}))
    gap(n,side,failed_read({3:CallError(msg)},n.readers[side].q))
    tick(n)
    result=n.reset_errors('both',None,SimpleNamespace())
    assert result.success, result.message
    for _ in range(3):tick(n)
    assert not n.fault and n.hold_requested and retained(n)==before
    assert_no_release(n)
    assert not feedback_gap(msg.replace('robstride_get_param_f32_host_id','send_mit'))


def missing_joint(n,side,mid,**extra):
    from rebot_vr_mock.rs_status import StatusTimeout
    error=StatusTimeout(n.channels[side],{mid},2,{})
    error.ack_diagnostics.update(channel=n.channels[side],expected_mode=2,
        missing_motor_ids=[mid],rejection_counts={},last_rejected={})
    error.ack_diagnostics.update(extra)
    missing(n,side,error)


@pytest.mark.parametrize("side", ["left","right"])
@pytest.mark.parametrize("fingers", [False,True])
@pytest.mark.parametrize("prior", [0,2])
def test_idle_position_then_distinct_ack_gaps_require_three_new_full_ticks(node,tmp_path,side,fingers,prior):
    # Missing position register followed by two incomplete arm command batches.
    import json
    n=start(node,tmp_path)
    idle(n,fingers)
    original=retained(n)
    gap(n,side)
    for mid in (2,5):
        for _ in range(prior):tick(n)
        missing_joint(n,side,mid)
        assert n.fault and not n.link.blocked and not n.link.streak
        assert not n.link.pending and n.hold_requested
        assert retained(n)==original
        # The partial proof must not authorize a restart or another owner.
        saved=json.loads((tmp_path/'motor-control-state.json').read_text())
        assert saved['link_recovery_blocked'] and 'link_hold_checkpoint' not in saved
    for expected in (1,2):
        tick(n)
        assert n.fault and n.link.streak==expected and retained(n)==original
    tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    assert retained(n)==original and n.link.history['samples']==3
    history=n.link.history['first_fault_timing'][side]
    assert history['read_failures'][0]['motor_id']==3
    assert [row['ack_diagnostics']['missing_motor_ids'] for row in history['subsequent']]==[[2],[5]]
    assert_no_release(n)


@pytest.mark.parametrize('cause', [
    'foreign_channel','wrong_mode','invalid_evidence','untyped','concurrent_velocity','moving',
    'changed_gain','changed_target','changed_position','changed_finger','changed_support','owner',
    'off','fault','replay_reply','repeat_reply','stale','wrong_motor','motor_flags','gravity',
])
def test_ack_after_read_does_not_hide_invalid_idle_evidence(node,tmp_path,cause):
    from rebot_vr_mock.rs_status import StatusTimeout
    from rebot_vr_mock.hardware_hold import MotorFault
    n=start(node,tmp_path)
    idle(n,False)
    gap(n)
    side='left'
    channel=n.channels[side]
    problem=StatusTimeout(channel,{4},2,{})
    if cause=='foreign_channel': problem=StatusTimeout(n.channels['right'],{4},2,{})
    if cause=='wrong_mode': problem=StatusTimeout(channel,{4},2,{4:0})
    if cause=='invalid_evidence': problem.ack_diagnostics.update(rejection_counts={'wrong_mode':1})
    if cause=='wrong_motor': problem.ack_diagnostics.update(missing_motor_ids=[3])
    if cause=='untyped': problem=RuntimeError(str(problem))
    if cause=='concurrent_velocity': problem.concurrent_velocity_failure={'error':'concurrent'}
    if cause=='moving': n.lease.allowed['right']=True
    if cause=='changed_gain': n.sessions[side].gains=((50.,4.),)+n.sessions[side].gains[1:]
    if cause=='changed_target': n.sessions[side].target[0]+=.02
    if cause=='changed_position': n.readers['right'].q[1]+=.02
    if cause=='changed_finger': n.grippers['right'].target+=.02
    if cause=='changed_support': n.sessions[side].feedforward[0]+=.01
    if cause=='owner': n.status_readers['right']=type(n.status_readers['right'])('right')
    if cause=='off': n.off_unconfirmed.add('right')
    if cause=='fault': problem=MotorFault(4,16)
    old=n.status_readers[side].latest(4)
    missing(n,side,problem)
    n.lease.allowed['right']=False
    if cause=='changed_position':n.readers['right'].q[1]-=.02
    if cause in ('replay_reply','repeat_reply'):
        if cause=='repeat_reply':
            tick(n)
            old=n.status_readers[side].latest(4)
        latest=n.status_readers[side].latest
        n.status_readers[side].latest=lambda mid: old if mid==4 else latest(mid)
    if cause=='stale': n.status_readers[side].stale=True
    if cause=='motor_flags': n.status_readers[side].flags=16
    if cause=='gravity': n.gravity_ready=lambda:False
    for _ in range(5):tick(n)
    assert n.fault and n.hold_requested and not n.link.history
    assert_no_release(n)


@pytest.mark.parametrize('missing_side', ['left','right'])
@pytest.mark.parametrize('case', ['verified','unrecorded','previous','changed_input','changed_after','changed_target'])
def test_ack_gaps_with_same_tick_peer_gravity(node,tmp_path,monkeypatch,missing_side,case):
    """The other arm may finish its regular compensation update before this read times out."""
    import time
    n=start(node,tmp_path)
    n.gravity_enabled=True
    monkeypatch.setattr(n,'count_publishers',lambda _:1)
    for s in ('left','right'):
        n.gravity.starts[s]=(time.monotonic()-2.,[0.]*6)
        n.gravity.update(s,[.2]*6,time.monotonic())
    idle(n,False)
    peer='right' if missing_side=='left' else 'left'
    arm=n.sessions[peer]
    original=retained(n)
    if case=='changed_input': arm.feedforward[0]+=.001
    if case=='changed_target': arm.target[0]+=.001
    if case in ('previous','unrecorded'):
        original_update=n.update_gravity_control
        def update(side):
            ok=original_update(side)
            if side==peer:
                arm.gravity_transition=(n.frames-1,(.2,)*6,(.200001,)*6) if case=='previous' else None
            return ok
        n.update_gravity_control=update
    n.gravity.update(peer,[.200001]*6,time.monotonic())
    gap(n,missing_side)
    if case=='changed_after': arm.feedforward[0]+=.000001
    for mid in (2,5):missing_joint(n,missing_side,mid)
    for _ in range(3):
        for s in ('left','right'):n.gravity.update(s,[.2]*6,time.monotonic())
        tick(n)
    if case=='verified':
        assert not n.fault and n.link.history['phase']=='hold_restored'
        assert n.link.history['samples']==3 and n.hold_requested and n.recovery_rearm
        assert arm.ack_feedforward==[.200001]*6
        assert retained(n)[missing_side]==original[missing_side]
        assert arm.target==original[peer][0] and arm.gains==original[peer][2]
    else:
        assert n.fault and not n.link.history
    assert_no_release(n)
