"""Exercise the motor owner with simulated RS replies only."""
import json
import time
from types import SimpleNamespace as NS

import pytest
from rebot_vr_mock.link_recovery import link_error, link_incident
from rebot_vr_mock.rs_status import StatusTimeout
from test_no_bulk_release import node, sink, tick, assert_no_release, Reader

LOST = '[Errno 19] No such device'
UNBOUND = ('robstride_get_param_f32_host_id failed: socketcan write failed: No such device or address '
           '(os error 6) (hint: can device/address is unavailable; check USB-CAN adapter and `ip link show`)')
SIDES = ('left','right')


def missing():
    return StatusTimeout("can0", {2}, 2, {})


@pytest.mark.parametrize('error', [LOST, UNBOUND, UNBOUND.replace('robstride_get_param_f32_host_id','send_mit'),
                                  str(missing()), "Motor 1, 5 on can1: no fresh mode 2 status"])
def test_transport_only(error):
    assert link_incident('left: '+error, dict(left=dict(error=error)), dict(left=UNBOUND))


@pytest.mark.parametrize('error', ["", "bad device", "fault 16", "Motor 2 on can1: no fresh mode 0 status",
                                  str(StatusTimeout("can0", {2}, 2, {2:0})), "stale "+LOST,
                                  "unknown", "motor 2 fault 4", None, LOST+"; position limit"])
def test_not_a_transport_fault(error):
    assert not link_error(error)
    assert not link_incident('left: '+LOST, dict(left=dict(error=LOST)), dict(left=error))
    assert not link_incident('left: '+LOST, dict(left=dict(error=error)), dict(left=UNBOUND))


class Replies:
    def __init__(self, side):
        self.side=side
        self.mode=2 if side=='right' else 0
        self.reports={}
        self.flags=0
        self.stale=False
        self.raise_missing=False

    def __call__(self, ids, since, mode, **kw):
        if self.raise_missing:
            self.raise_missing=False
            raise missing()
        reply=mode if mode is not None else self.mode
        for mid in ids:
            self.reports[mid]=dict(motor_id=mid,mode=reply,flags=self.flags,received=time.time())
        return dict.fromkeys(ids,reply)

    def latest(self, mid):
        r=self.reports.get(mid)
        return dict(r, received=r['received']-5) if r and self.stale else r

    def close(self):
        pass


def make(node,tmp_path):
    node.manual_enable=node.hold_requested=node.preserve_planning_support=True
    node.args.state_file=str(tmp_path/'motor-control-state.json')
    for side in SIDES:
        node.status_readers[side]=Replies(side)
        node.readers[side].gripper_zero_native=0.
    return node


def driving(node,tmp_path):
    n=make(node,tmp_path)
    for reader in n.status_readers.values():reader.mode=0
    n.start_motors()
    tick(n)
    assert not n.fault
    n.status_readers['left'].raise_missing=True
    tick(n)
    assert n.fault == 'left: '+str(missing())
    assert not json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    return n


def test_missing_ack_restores_only_held_session(node,tmp_path):
    n=driving(node,tmp_path)
    before={s:tuple(n.sessions[s].target) for s in SIDES}
    for _ in range(2):
        tick(n)
        assert n.fault
    tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    assert not n.side_errors and not n.first_fault_timing
    assert n.link.history['phase']=='hold_restored'
    assert n.link.history['fault']=='left: '+str(missing())
    assert n.lease.reference_time==float('-inf') and not any(n.tracking.values())
    record=json.loads((tmp_path/'motor-control-state.json').read_text())
    assert record['last_link_recovery']==n.link.history and not record['fault']
    handoff=json.loads((tmp_path/'motor-hold-targets.json').read_text())
    assert set(handoff['arms'])==set(SIDES)
    for s in SIDES:
        assert tuple(handoff['arms'][s]['arm']['target'])==before[s]==tuple(n.sessions[s].target)
        assert all(sum(c[0]=='enable' for c in m.calls)==1 for m in n.readers[s].motors)
    assert_no_release(n)


@pytest.mark.parametrize('problem',['release','isolation','stale','flags','lease','secondary','mode','save','session'])
def test_disqualification(node,tmp_path,monkeypatch,problem):
    n=driving(node,tmp_path)
    tick(n)
    if problem=='release':n.released_sides.add('left')
    if problem=='isolation':n.sessions['right'].isolated.add(3)
    if problem=='stale':n.status_readers['right'].stale=True
    if problem=='flags':n.status_readers['right'].flags=16
    if problem=='lease':n.lease.allowed['left']=True
    if problem=='secondary':
        n.record_fault(RuntimeError('gravity error'),'left')
        n.record_fault(missing(),'left')
    if problem=='mode':n.record_fault(StatusTimeout("can0", {1}, 2, {1:0}),'left')
    if problem=='session':n.status_readers['left']=Replies('left')
    if problem=='save':
        def fail(**kw):raise OSError("disk")
        monkeypatch.setattr(n,'save_control_state',fail)
    for _ in range(5):tick(n)
    assert n.fault and n.hold_requested and not n.link.history
    assert_no_release(n)


def test_rebind_is_atomic_and_idle_only(node,tmp_path,monkeypatch):
    n=make(node,tmp_path)
    original=n.readers
    n.feedback_errors={'left':UNBOUND}
    calls=[]
    def new(ch,zero,side,anchor):
        r=Reader()
        r.close=lambda:calls.append(('close',side))
        r.gripper_zero_native=zero
        return r
    monkeypatch.setattr(sink,'Reader',new)
    monkeypatch.setattr(sink,'RSStatus',Replies)
    monkeypatch.setattr(sink.socket,'if_nametoindex',lambda ch:1 if ch=='left' else 2)
    n.sessions['left']=NS()
    n.poll_transport()
    n.sessions.clear()
    assert not calls and n.readers is original
    n.poll_transport()
    assert n.link.rebinds==1 and n.readers is not original
    assert n.raw=={} and n.feedback_errors
    tick(n)
    n.poll_transport()
    assert not n.feedback_errors and n.link.state['phase']=='feedback_restored'
    assert not any(m.calls for r in n.readers.values() for m in r.motors)


@pytest.mark.parametrize('change',['serial','index','lost'])
def test_reader_transaction_rollback(node,tmp_path,monkeypatch,change):
    n=make(node,tmp_path)
    original=n.readers
    n.feedback_errors={'right':LOST}
    closes=[]
    def new(ch,zero,side,anchor):
        r=Reader()
        r.close=lambda:closes.append(side)
        return r
    monkeypatch.setattr(sink,'Reader',new)
    monkeypatch.setattr(sink,'RSStatus',Replies)
    ids=iter([1,2,3,4])
    monkeypatch.setattr(sink.socket,'if_nametoindex',lambda ch:next(ids))
    mapping=iter([n.channels,dict(left='right',right='left')])
    if change=='serial':monkeypatch.setattr(sink,'resolve_channels',lambda _:next(mapping))
    if change=='lost':monkeypatch.setattr(sink,'resolve_channels',lambda _: (_ for _ in ()).throw(OSError()))
    n.poll_transport()
    assert n.link.failures==1 and n.readers is original and n.feedback_errors
    assert set(closes)==(set() if change=='lost' else set(SIDES))
    n.poll_transport()
    assert n.link.failures==1


def inhibited(node,tmp_path):
    n=make(node,tmp_path)
    n.record_fault(RuntimeError(LOST),'left')
    n.record_fault(RuntimeError(UNBOUND),'right')
    n.record_fault(RuntimeError(UNBOUND),'left')
    n.args.reconnect_fault=n.fault
    tick(n)
    return n


def sample(n):
    tick(n)
    n.link.retry_at=0.
    n.poll_transport()


@pytest.mark.parametrize('mode',['mixed','stopped','read_error','different','flag','stale','second_fault','incomplete','save'])
def test_inhibited_owner(node,tmp_path,monkeypatch,mode):
    n=inhibited(node,tmp_path)
    if mode!='mixed':n.status_readers['right'].mode=0
    sample(n)
    assert n.fault and n.link.streak==1
    n.poll_transport()
    assert n.fault and n.link.streak==1  # same frame is not new evidence
    if mode=='read_error':n.status_readers['right'].raise_missing=True
    if mode=='different':n.status_readers['left'].mode=2
    if mode=='flag':n.status_readers['right'].flags=1
    if mode=='stale':n.status_readers['left'].stale=True
    if mode=='second_fault':
        n.record_fault(RuntimeError('gravity error'),'left')
        n.record_fault(RuntimeError(UNBOUND),'left')
    if mode=='save':
        def fail(**kw):raise OSError("disk")
        monkeypatch.setattr(n,'save_control_state',fail)
    if mode=='incomplete':
        n.readers['left'].motors.pop()
    sample(n)
    if mode=='stopped':
        assert not n.fault and n.released_sides==set(SIDES) and n.link.history['phase']=='stopped'
    elif mode=='mixed':
        assert n.fault and n.link.state['phase']=='handoff_required' and n.link.state['restored']
        assert n.link.state['unattached']==['right'] and n.link.state['running']==dict(left=0,right=7)
        n.status_readers['right'].mode=0
        sample(n)
        assert n.fault
        sample(n)
        assert not n.fault
    else:
        assert n.fault and not n.released_sides
    assert not n.sessions and not n.grippers and n.manual_enable and n.hold_requested
    assert not any(m.calls for r in n.readers.values() for m in r.motors)
    assert not json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']


@pytest.mark.parametrize('event', ['same','changed_pose','partial','wrong_serial','new_fault','calibration',
                                   'corrupt','manual_release','wrong_mode','wrong_gravity','different_target'])
def test_usb_restore_is_for_exact_verified_commands_only(node,tmp_path,event):
    n=make(node,tmp_path)
    for reader in n.status_readers.values():reader.mode=0
    n.start_motors()
    tick(n)
    assert n.link.last_hold
    if event=='different_target':
        n.sessions['right'].target[0]+=.2
    n.record_fault(RuntimeError(LOST),'left')
    path=tmp_path/'motor-control-state.json'
    saved=json.loads(path.read_text())
    if event=='different_target':
        assert 'link_hold_checkpoint' not in saved
        return
    packet=saved['link_hold_checkpoint']
    assert set(packet['arms'])==set(SIDES)
    assert not json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    n.sessions.clear()
    n.grippers.clear()
    n.status_readers['right'].mode=2
    for r in n.readers.values():
        for m in r.motors:m.calls.clear()
    n.args.reconnect_fault=n.fault
    n.link=sink.LinkRecovery()
    if event=='wrong_serial':packet['adapter_serials']['left']='wrong'
    if event=='new_fault':packet['first']+=1.
    if event=='calibration':packet['arms']['right']['zero_native']+=.1
    if event=='corrupt':packet['arms']['right']['target'][0]=float('nan')
    if event=='wrong_gravity':packet['gravity']=not packet['gravity']
    if event=='manual_release':saved['released_sides']=['left']
    if event=='partial':del packet['arms']['left']
    path.write_text(json.dumps(saved))
    n.load_control_state()
    sample(n)
    if event=='changed_pose':n.readers['right'].q[6]+=.02
    if event=='wrong_mode':n.status_readers['right'].mode=0
    sample(n)
    handoff=json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    if event=='same':
        assert n.link.state['phase']=='handoff_prepared' and not n.fault
        assert n.released_sides=={'left'} and set(handoff)=={'right'}
        assert handoff['right']['arm']['target']==packet['arms']['right']['target']
        assert handoff['right']['gripper']['target']==[packet['arms']['right']['gripper']]
        assert 'link_hold_checkpoint' not in json.loads(path.read_text())
    else:
        assert n.fault and not handoff
    assert n.hold_requested and n.manual_enable and not n.sessions
    assert not any(m.calls for r in n.readers.values() for m in r.motors)


READ_GAP = ('robstride_get_param_f32_host_id failed: parameter 0x7019 '
            'not received within 100ms for host_id 0xFD')


@pytest.mark.parametrize('side', SIDES)
@pytest.mark.parametrize('first,second', [
    (StatusTimeout('can1',{3},2,{}), READ_GAP),
    (TimeoutError(READ_GAP), READ_GAP.replace('7019','701B')),
    (RuntimeError('Stale gripper feedback: age=107.6 ms'), READ_GAP),
    (RuntimeError('Stale motor position feedback: age=121.9 ms, loop_gap=56.2 ms'), READ_GAP),
])
def test_armed_read_gap_recovers_without_releasing_or_replaying(node,tmp_path,side,first,second):
    n=make(node,tmp_path)
    for reader in n.status_readers.values():reader.mode=0
    n.start_motors()
    tick(n)
    n.hold_requested=False
    n.lease.allowed[side]=True
    n.record_fault(first,side)
    assert n.hold_requested
    reader=n.readers[side]
    original=reader.read
    reader.read=lambda: (_ for _ in ()).throw(TimeoutError(second))
    tick(n)
    reader.read=original
    assert n.feedback_errors[side]==second
    for _ in range(4):tick(n)
    assert n.fault and not n.feedback_errors and n.link.streak==0
    n.lease.allowed[side]=False
    for _ in range(2):
        tick(n)
        assert n.fault
    tick(n)
    assert not n.fault and n.hold_requested and n.recovery_rearm
    assert n.link.history['fault']==f'{side}: {first}'
    assert n.link.history['side_errors']=={side:second}
    assert not any(n.tracking.values())
    assert_no_release(n)


@pytest.mark.parametrize('detail',[
    READ_GAP.replace('7019','7005'), READ_GAP.replace('0xFD','0xFF'),
    'Gripper encoder turn unresolved', 'Invalid position response',
    'motor 7 fault 2','timed out','Gripper goal out of bounds',
])
def test_read_gap_never_masks_another_failure(node,tmp_path,detail):
    n=driving(node,tmp_path)
    n.record_fault(RuntimeError(detail),'left')
    n.record_fault(RuntimeError(READ_GAP),'left')
    for _ in range(4):tick(n)
    assert n.fault and n.link.blocked and not n.link.history
    assert_no_release(n)


def test_gap_drops_only_unacknowledged_gripper_requests(node,tmp_path):
    n=make(node,tmp_path)
    for reader in n.status_readers.values():reader.mode=0
    n.start_motors()
    tick(n)
    acknowledged=n.grippers['right'].ack_target
    n.planning_gripper_targets={'left':n.grippers['left'].ack_target+.2,'right':acknowledged}
    n.record_fault(TimeoutError(READ_GAP),'left')
    assert n.planning_gripper_targets=={'right':acknowledged}
    assert_no_release(n)


@pytest.mark.parametrize("node",[{"preserve_planning_support":True,"gravity_compensation":True}],indirect=True)
def test_source_returns_during_gap_without_changing_frozen_support(node,tmp_path,monkeypatch):
    n=make(node,tmp_path)
    monkeypatch.setattr(n, "count_publishers", lambda topic: 1)
    for reader in n.status_readers.values():reader.mode=0
    n.start_motors()
    for side in SIDES:
        n.gravity.starts[side]=(time.monotonic()-2.,[0.]*6)
    tick(n)
    assert set(n.gravity_waiting)==set(SIDES)
    n.record_fault(TimeoutError(READ_GAP),'right')
    previous={side:list(n.sessions[side].feedforward) for side in SIDES}
    for _ in range(4):
        tick(n)
        assert n.fault and n.gravity_waiting
    for _ in range(3):
        for side in SIDES:
            n.gravity.update(side,[.2]*6,time.monotonic())
        tick(n)
    assert not n.gravity_waiting and not n.fault and n.hold_requested
    assert all(n.sessions[side].feedforward==previous[side] for side in SIDES)
    assert_no_release(n)
