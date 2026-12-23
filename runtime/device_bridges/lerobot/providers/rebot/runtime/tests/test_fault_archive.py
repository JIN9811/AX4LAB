"""Offline unit tests: extract only pure archive and owner methods, never import ROS."""
import ast
import copy
import json
import math
import os
import time
import uuid
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT=Path(__file__).resolve().parents[1]
SIDES=('left','right')
SERIALS={'left':'L','right':'R'}
SIDE_SCHEMA='schema'
MotorFault=ValueError
Trigger=NS(Response=NS)
tree=ast.parse((ROOT/'tools/hardware_sink.py').read_text())
cls=next(c for c in tree.body if isinstance(c,ast.ClassDef) and c.name=='MotorSink')
cls.bases=[]
cls.body=[f for f in cls.body if getattr(f,'name','') in {
    'cache_fault_sample','archive_first_fault','load_control_state','publish_interrupted_hold','record_fault','save_control_state','save_hold_targets'}]
writer=next(f for f in tree.body if getattr(f,'name','')=='write_fault_archive')
exec(compile(ast.Module(body=[writer,cls],type_ignores=[]),'sink','exec'))


@pytest.fixture
def owner(tmp_path):
    n=MotorSink()
    n.args=NS(state_file=tmp_path/'motor-control-state.json')
    n.off_unconfirmed=set()
    n.fault_samples={};n.fault='';n.released_sides=set()
    n.sessions={s:NS(ack_target=[1.]*6,ack_feedforward=[.5]*6,isolated=set(),touched=[1]*6) for s in SIDES}
    n.grippers={s:NS(ack_target=7.,isolated=False,touched=True) for s in SIDES}
    n.pending=[];n.fault_writer=NS(submit=lambda key,fn:n.pending.append(fn))
    n.telemetry=NS(snapshot=lambda:{})
    n.hold=lambda *args,**kwargs:None
    n.get_logger=lambda:NS(error=lambda message:None)
    n.recovery=NS(incident=None)
    n.first_fault_timing={};n.arm_timing={};n.loop_timing={};n.recovery_saved={}
    n.side_errors={};n.gravity_enabled=True;n.resume_targets={s:{'arm':'old'} for s in SIDES}
    for s in SIDES:
        n.cache_fault_sample(s,[.1]*7,time.monotonic(),NS(sec=100,nanosec=42))
    return n


def test_archive_after_invalidation_once(owner,tmp_path):
    n=owner
    n.sessions['left'].ack_target[0]=99.
    n.record_fault(RuntimeError('disconnect'),'left')
    assert json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']=={}
    n.record_fault(RuntimeError('later'),'right')
    assert len(n.pending)==1 and not (tmp_path/'motor-fault-archive').exists()
    n.pending.pop()()
    path,=(tmp_path/'motor-fault-archive').glob('*.json')
    body=json.loads(path.read_bytes())
    assert body['fault']=='left: disconnect' and body['diagnostic_only'] is True
    assert body['samples']['left']['ack_target']==[1.]*6
    assert body['samples']['right']['ack_feedforward']==[.5]*6
    assert body['samples']['right']['gripper_ack_target']==7.
    assert body['samples']['right']['acquired_ros_ns']==100000000042
    assert 'arms' not in body and path.stat().st_mode&0o777==0o600


@pytest.mark.parametrize('issue',['nan','stale','partial','isolated','changed','released','gripper','feedforward'])
def test_no_invalid_or_rebound_sample(owner,issue):
    n=owner;n.fault_samples.clear()
    q=[.2]*7;at=time.monotonic()
    if issue=='nan':q[-1]=math.nan
    if issue=='stale':at-=.5
    if issue=='partial':n.sessions['left'].touched=[]
    if issue=='isolated':n.grippers['left'].isolated=True
    if issue=='gripper':n.grippers['left'].ack_target=None
    if issue=='feedforward':n.sessions['left'].ack_feedforward[2]=math.inf
    n.cache_fault_sample('left',q,at,NS(sec=20,nanosec=1))
    if issue=='changed':n.sessions['left']=copy.copy(n.sessions['left'])
    if issue=='released':n.released_sides.add('left')
    n.record_fault(RuntimeError('fault'),'left')
    n.pending.pop()()
    path,=(n.args.state_file.parent/'motor-fault-archive').glob('*.json')
    assert json.loads(path.read_text())['samples']=={}


def test_archive_unavailable_cannot_block_invalidation(owner,tmp_path):
    n=owner
    def fail(*args):raise OSError('disk')
    n.fault_writer.submit=fail
    n.record_fault(RuntimeError('usb'),'right')
    assert n.fault=='right: usb' and n.resume_targets=={}
    assert json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']=={}


def test_last_good_ack_stays_historical(owner,tmp_path):
    n=owner
    n.fault_samples['left'][2]['acquired_monotonic']-=1.
    n.sessions['left'].ack_target=[4.]*6
    n.cache_fault_sample('left',[.4]*7,time.monotonic(),NS(sec=0,nanosec=0))
    n.record_fault(RuntimeError('disconnect'),'left')
    n.pending.pop()()
    path,=(tmp_path/'motor-fault-archive').glob('*.json')
    body=json.loads(path.read_text())
    sample=body['samples']['left']
    assert sample['ack_target']==[1.]*6 and sample['measured']==[.1]*7
    assert sample['stale_at_fault'] is True and sample['age_at_fault_s']>=1.
    assert 'success' not in sample and 'success' not in body


def test_worker_cannot_hold_up_invalidation_on_slow_disk(owner,tmp_path,monkeypatch):
    from rebot_vr_mock.latest_telemetry import LatestTelemetry
    entered,release,returned=threading.Event(),threading.Event(),threading.Event()
    n=owner;n.fault_writer=LatestTelemetry(max_pending=2)
    def blocked(folder,packet):
        entered.set()
        release.wait(2.)
        raise OSError('simulated storage failure')
    monkeypatch.setitem(globals(),'write_fault_archive',blocked)
    def trip():
        n.record_fault(RuntimeError('disconnect'),'right')
        returned.set()
    call=threading.Thread(target=trip)
    try:
        call.start()
        assert entered.wait(1.) and returned.wait(1.)
        assert n.resume_targets=={} and n.fault=='right: disconnect'
        assert json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']=={}
    finally:
        release.set()
        call.join(2.)
        assert n.fault_writer.close()
    assert n.fault_writer.snapshot()['errors']==1


def test_primary_write_failure_preserves_archive(owner, tmp_path):
    def failed_write():
        raise OSError('state file unavailable')
    owner.save_control_state = failed_write
    with pytest.raises(OSError, match='state file unavailable'):
        owner.record_fault(RuntimeError('link'), 'left')
    assert owner.fault == 'left: link'
    callback, = owner.pending
    callback()
    f, = (tmp_path/'motor-fault-archive').glob('*.json')
    assert json.loads(f.read_bytes())['samples']['right']['ack_target'] == [1.]*6


@pytest.mark.parametrize('drain', [True, False])
def test_archive_close_drains_only_opted_in_workers(drain):
    from rebot_vr_mock.latest_telemetry import LatestTelemetry
    entered = threading.Event()
    release = threading.Event()
    seen = []
    worker = LatestTelemetry(max_pending=2)
    try:
        worker.submit('busy', lambda: (entered.set(), release.wait(2.)))
        assert entered.wait(.5)
        worker.submit('fault', lambda: seen.append('saved'))
        assert not worker.close(timeout=0., drain=drain)
        assert not worker.submit('late', lambda: seen.append('late'))
    finally:
        release.set()
        assert worker.close(timeout=1., drain=drain)
    assert seen == (['saved'] if drain else [])


def test_fault_transition_keeps_exact_ack_even_when_worker_never_runs(owner,tmp_path,monkeypatch):
    """Simulate loss of the writer between releasing the handoff and its callback."""
    n=owner
    n.raw={'left':[9.]*7,'right':[8.]*7}  # the failed batch must not replace the acknowledged sample
    n.sessions['right'].ack_target=[2.]*6
    observed=[]
    save=MotorSink.save_hold_targets
    def verify_before_clear(self):
        observed.append(json.loads(self.args.state_file.read_bytes()))
        return save(self)
    monkeypatch.setattr(MotorSink,'save_hold_targets',verify_before_clear)
    n.record_fault(OSError('CAN detached'),'left')
    n.pending.clear()
    n.record_fault(OSError('further socket error'),'right')
    packet=observed[0]['interrupted_hold']
    assert packet==observed[1]['interrupted_hold']
    assert packet['samples']['right']['ack_target']==[1.]*6
    assert packet['samples']['right']['ack_feedforward']==[.5]*6
    assert packet['samples']['right']['measured']==[.1]*7
    assert packet['samples']['right']['gripper_ack_target']==7.
    assert packet['diagnostic_only'] and 'arms' not in packet
    assert not n.resume_targets and not (tmp_path/'motor-fault-archive').exists()
    assert json.loads((tmp_path/'motor-hold-targets.json').read_bytes())['arms']=={}


def test_no_async_writer_still_retains_primary_record(owner,tmp_path):
    n=owner
    n.fault_writer=None
    n.fault_samples.clear()
    n.cache_fault_sample('right',[.7]*7,time.monotonic(),NS(sec=100,nanosec=8))
    n.record_fault(OSError('CAN detached'),'left')
    doc=json.loads(n.args.state_file.read_bytes())
    assert doc['interrupted_hold']['samples']['right']['measured']==[.7]*7
    assert not n.pending and not n.resume_targets


@pytest.mark.parametrize('changed',['same','serial','side','stamp','fault','disabled','legacy','malformed'])
def test_restore_only_the_interrupted_record_never_a_command(owner,tmp_path,changed):
    n=owner
    n.record_fault(OSError('CAN detached'),'left')
    doc=json.loads(n.args.state_file.read_bytes())
    record=doc['interrupted_hold']
    if changed=='serial':record['adapter_serials']['right']='changed'
    if changed=='side':record['side_schema']='other'
    if changed=='stamp':record['first_fault']-=1.
    if changed=='fault':record['fault']='left: earlier disconnect'
    if changed=='disabled':record['diagnostic_only']=False
    if changed=='legacy':del doc['interrupted_hold']
    if changed=='malformed':doc['interrupted_hold']=['bad']
    n.args.state_file.write_text(json.dumps(doc))
    n.resume_targets={}
    n.load_control_state()
    assert n.fault=='left: CAN detached' and not n.resume_targets
    assert bool(n.interrupted_hold)==(changed=='same')
    if changed=='same':
        n.pending.clear()
        n.publish_interrupted_hold()
        n.pending.pop()()
        n.publish_interrupted_hold()
        n.pending.pop()()
        archive,=(tmp_path/'motor-fault-archive').glob('*.json')
        assert json.loads(archive.read_bytes())==record
    n.fault=''
    n.side_errors={};n.first_fault_timing={}
    n.sessions={};n.grippers={};n.teaching={s:NS(engaged=False) for s in SIDES}
    n.save_control_state()
    assert 'interrupted_hold' not in json.loads(n.args.state_file.read_bytes())
    assert n.resume_targets=={}


def test_conflicting_copy_cannot_be_replaced(owner,tmp_path):
    n=owner
    n.record_fault(OSError('CAN detached'),'right')
    n.pending.pop()()
    path,=(tmp_path/'motor-fault-archive').glob('*.json')
    preserved=path.read_bytes()
    packet=dict(n.interrupted_hold,pid=123456789)
    with pytest.raises(ValueError,match="Conflicting"):
        write_fault_archive(path.parent,packet)
    assert path.read_bytes()==preserved and not list(path.parent.glob('*.part'))
