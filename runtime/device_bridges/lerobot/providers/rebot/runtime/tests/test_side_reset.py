"""Single-arm reset bookkeeping using the in-memory motor owner fixture."""
import json
from copy import deepcopy

import pytest
from rebot_vr_mock.hardware_hold import MotorFault
from rebot_vr_mock.motor_recovery import MotorRecovery
from rebot_vr_mock.rs_status import StatusTimeout
from test_manual_torque import node, prepare_reset, request, reset_request


@pytest.mark.parametrize('first,peer',[('left','right'),('right','left')])
def test_verified_side_only_then_other_after_reload(node,tmp_path,first,peer):
    prepare_reset(node)
    path=tmp_path/'state.json'
    node.args.state_file=str(path)
    node.record_fault(MotorFault(3,16),'left')
    node.record_fault(MotorFault(2,2),'right')
    node.record_fault(RuntimeError('second error'),peer)
    origin=deepcopy(node.first_fault_timing[peer])
    node.off_unconfirmed.add(peer)
    assert reset_request(node,first).success
    assert node.fault==f"{peer}: {origin['error']}"
    assert node.side_errors=={peer:'second error'} and node.first_fault_timing=={peer:origin}
    assert node.off_unconfirmed=={peer} and node.hold_requested
    assert not request(node,first,True).success
    assert all(m.calls==[('clear',)] for m in node.readers[first].motors)
    assert all(not m.calls for m in node.readers[peer].motors)
    assert not node.status_readers[peer].calls
    saved=json.loads(path.read_text())
    assert saved['fault']==node.fault and saved['link_recovery_blocked']
    assert saved['off_unconfirmed']==[peer]
    if peer=='left':assert saved['motor_recovery']['incident']['side']==peer
    else:assert saved['motor_recovery']['incident'] is None
    node.load_control_state()
    node.recovery=MotorRecovery(node.persist_recovery,node.recovery_saved)
    assert reset_request(node,peer).success
    assert not node.fault and not node.side_errors and not node.first_fault_timing
    assert node.recovery.incident is None and not node.off_unconfirmed
    assert node.hold_requested and node.released_sides=={'left','right'}
    assert all(m.calls==[('clear',)] for r in node.readers.values() for m in r.motors)


@pytest.mark.parametrize('issue',['global','missing','peer','mismatch','failed','unconfirmed'])
def test_ambiguous_or_unrelated_records_survive(node,issue):
    prepare_reset(node)
    node.record_fault(MotorFault(2,16),'left')
    if issue=='global':node.record_fault(RuntimeError('controller error'),'control')
    if issue=='missing':node.first_fault_timing={}
    if issue=='peer':node.recovery.incident['side']='right'
    if issue=='mismatch':node.fault='unattributed'
    if issue=='failed':node.recovery.state['phase']='FAILED'
    if issue=='unconfirmed':node.off_unconfirmed.add('right')
    original=deepcopy((node.fault,node.side_errors,node.first_fault_timing,node.recovery.incident))
    assert reset_request(node,'left').success
    assert original==(node.fault,node.side_errors,node.first_fault_timing,node.recovery.incident)
    assert not request(node,'both',True).success


@pytest.mark.parametrize('size',[0,6,8])
def test_incomplete_bank_cannot_pass(node,size):
    prepare_reset(node)
    reader=node.readers['left']
    reader.motors=(reader.motors*2)[:size]
    assert not reset_request(node,'left').success
    assert all(not m.calls for r in node.readers.values() for m in r.motors)


@pytest.mark.parametrize('bad',[{}, {1:False}, {1:0,2:0}, {1:0.0}, {2:0}])
@pytest.mark.parametrize('phase',['probe','clear'])
def test_confirm_exact_motor_and_integer_mode(node,bad,phase):
    prepare_reset(node)
    def report(ids,stamp,mode,allow_fault=False):
        if ids==[1] and allow_fault==(phase=='probe'):return bad
        return {ids[0]:0}
    report.close=lambda:None
    node.status_readers['left']=report
    assert not reset_request(node,'left').success
    assert not node.status_readers['right'].calls
    if phase=='clear':
        assert node.off_unconfirmed=={'left'} and node.fault
        assert node.readers['left'].motors[0].calls==[('clear',)]
    else:assert not any(m.calls for m in node.readers['left'].motors)


def test_missing_clear_ack_retries_only_selected_read(node):
    prepare_reset(node)
    calls=[]
    def delayed(ids,stamp,mode,allow_fault=False):
        calls.append((ids[0],mode))
        if mode==0 and ids==[3]:raise StatusTimeout('can1',{3},0,{})
        return {ids[0]:0}
    delayed.close=lambda:None
    node.status_readers['left']=delayed
    assert reset_request(node,'left').success
    assert calls.count((3,None))==2 and calls.count((3,0))==1
    assert all(m.calls==[('clear',)] for m in node.readers['left'].motors)
    assert not node.status_readers['right'].calls


def test_state_write_failure_preserves_latch_without_replay(node,tmp_path,monkeypatch):
    prepare_reset(node)
    node.args.state_file=str(tmp_path/'state.json')
    node.record_fault(MotorFault(2,16),'left')
    original=deepcopy((node.fault,node.side_errors,node.first_fault_timing,node.recovery.incident))
    def fail():raise OSError('write failed')
    with monkeypatch.context() as patch:
        patch.setattr(node,'save_hold_targets',fail)
        result=reset_request(node,'left')
    assert not result.success and 'state write failed' in result.message
    assert original==(node.fault,node.side_errors,node.first_fault_timing,node.recovery.incident)
    assert json.loads((tmp_path/'state.json').read_text())['fault']==node.fault
    assert not request(node,'left',True).success
    assert all(m.calls==[('clear',)] for m in node.readers['left'].motors)


@pytest.mark.parametrize('side,peer',[('left','right'),('right','left')])
def test_shared_reset_only_clears_released_side(node,side,peer):
    node.start_motors()
    session=node.sessions[peer]
    node.record_fault(MotorFault(2,16),side)
    assert request(node,side,False).success
    prepare_reset(node)
    result=reset_request(node,'both')
    assert result.success, result.message
    assert not node.fault and node.sessions[peer] is session and node.hold_requested
    assert not node.status_readers[peer].calls
    assert all(('clear',) in m.calls for m in node.readers[side].motors)
    assert all(('clear',) not in m.calls and ('disable',) not in m.calls for m in node.readers[peer].motors)


@pytest.mark.parametrize('changed',[False,True])
def test_standalone_mixed_arm_skips_running_and_clean_motors(node,changed):
    import time
    node.args.command='reset-errors'
    prepare_reset(node)
    node.record_fault(MotorFault(2,16),'right')
    class Report:
        reads=0
        def __call__(self,ids,stamp,mode,allow_fault=False):
            mid,=ids
            if mid==2:self.reads+=1
            self.mode=0 if mid in (2,7) else 2
            if mid==2 and changed and self.reads>1:self.mode=2
            return {mid:self.mode}
        def latest(self,mid):
            return dict(received=time.time(),mode=self.mode,flags=16 if mid==2 else 0)
        def close(self):pass
    node.status_readers['right']=Report()
    result=reset_request(node,'both')
    assert result.success is not changed
    assert bool(node.fault)==changed
    assert not node.released_sides and not node.sessions
    for side,reader in node.readers.items():
        for mid,motor in enumerate(reader.motors,1):
            assert motor.calls==([('clear',)] if (side,mid)==('right',2) and not changed else [])


def test_feature_bit_even_when_no_off_pending(node,monkeypatch):
    packets=[]
    with monkeypatch.context() as patch:
        patch.setattr(node.telemetry,'submit',lambda key,fn:fn())
        patch.setattr(node,'deliver_status',lambda payload:packets.append(json.loads(payload)))
        node.report()
    assert packets[-1]['single_arm_reset'] is True and packets[-1]['off_unconfirmed']==[]
