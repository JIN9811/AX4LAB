import json
from types import SimpleNamespace as NS
import pytest
from device_bridges.lerobot import live_platen as lp
from experiments.removal import AUTO_TASK

def example():
    return dict(timestamp=99.9, utm=dict(layout_revision=3,requested_layout_revision=3,mode='serial',
        gap_source='serial', serial_connected=True, serial_received_at=99.9, applied=True, gap_mm=367.,
        requested_gap_mm=367.,contacts=dict(lower=[0,0,.085],upper=[0,0,.452])))

@pytest.mark.parametrize("field,wrong", [
    ('applied',False),('layout_revision',2),('requested_layout_revision',4),
    ('gap_source','manual'),('mode','manual'),('serial_received_at',97.99),
    ('serial_received_at',100.01),('serial_received_at',float('nan')),('serial_connected',False),
    ('contacts',{}),('contacts',dict(lower=[0,0,.085],upper=[0,0,.084])),
    ('requested_gap_mm',28.45),('gap_mm',None)])
def test_platen_stale_or_retained_not_ready(field,wrong):
    scene=example()
    assert lp.check(scene,3,100.)['ready']
    scene['utm'][field]=wrong
    assert not lp.check(scene,3,100.)['ready']

def test_frozen_scene_not_live():
    scene=example()
    scene['timestamp']=95.
    assert not lp.check(scene,3,100.)['ready']
    assert not lp.check({},3,100.)['ready']

def test_man_requires_live_surface_before_submission(tmp_path,monkeypatch):
    root=tmp_path/'.runtime/workcell-scene'
    root.mkdir(parents=True)
    provider=NS(paths=NS(runtime_root=tmp_path))
    (root/'moveit-status.json').write_text(json.dumps(dict(timestamp=99.9,revision=3,source_revision=3,state='connected')))
    scene=example()
    scene['utm'].update(gap_mm=28.45,requested_gap_mm=28.45,serial_connected=False)
    path=root/'live.json'
    path.write_text(json.dumps(scene))
    monkeypatch.setattr(lp.time,'time',lambda:100.)
    for task in (AUTO_TASK,'printer-scale-utm-left','printer-scale-utm-right'):
        assert not lp.observe(provider)['ready']
        assert lp.uses_platen(dict(task_id=task,target='physical',mode='planning'))
        assert not lp.uses_platen(dict(task_id=task,target='isaac',mode='planning'))
    path.write_text(json.dumps(example()))
    assert lp.observe(provider)['ready']
    path.write_text('invalid')
    assert not lp.observe(provider)['ready']

@pytest.mark.asyncio
async def test_actual_dispatch_fails_before_post_without_live_position(monkeypatch):
    from device_bridges.lerobot import saved_runs as sr
    from unittest.mock import AsyncMock
    payload=dict(mtc_task=dict(task_id=AUTO_TASK,revision=2,target='physical',mode='planning'),
        research=dict(run_id='r',experiment_id='e',loop_id='loop-0',specimen_id='s'),
        runtime_mode='live',confirm_live_execute=True,dry_run=False)
    calls=[]
    async def request(method,path,*args):
        calls.append((method,path))
        assert method=='GET'
        if path=='/status':
            return dict(backend=dict(research_binding=1,mode='planning',environment='physical'))
        return dict(runs=[])
    monkeypatch.setattr(sr,'reviewed_removal',AsyncMock(return_value=True))
    monkeypatch.setattr(sr,'_request',request)
    result=await sr._call("start", payload,provider=NS())
    assert result['not_dispatched'] and result['failure_code']=='RS_UTM_SURFACE_UNAVAILABLE'
    assert not any(m=='POST' for m,p in calls)

def test_unknown_rejection_keeps_first_failing_step_without_authorising_motion():
    from device_bridges.lerobot import saved_runs as sr
    record=dict(id='f',status='FAILED',error='last error',events=[
        dict(node_id='view',status='SUCCESS',message='ok'),
        dict(node_id='pick',status='FAILURE',message='a failure never seen before'),
        dict(node_id='other',status='FAILURE',message='last error')])
    assert sr.first_failure(record)==dict(node='pick',detail='a failure never seen before')
    assert sr.first_failure(dict(record,status='SUCCEEDED')) is None
