from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from device_bridges.lerobot import saved_runs as bridge
from app import platen_return as pr


def fixture():
    task = dict(task_id="utm-pick-auto",revision=2,target="physical", mode="planning")
    research = dict(run_id="r",experiment_id="e",specimen_id="s",loop_id="loop-0",print_job_id="77")
    request = dict(mtc_task=task,research=research,dry_run=False,confirm_live_execute=True,runtime_mode="live")
    grant = dict(source="a"*32, approval="b"*32, operator_confirmed=True, platen_return_review="c"*64)
    failed = dict(task_id=task["task_id"],revision=2,mode="planning",status="FAILED",execution_target="physical",
                  id=grant["source"],research=dict(research,target="physical"),plan_only=False,
                  platen_return_review=grant["platen_return_review"])
    backend = dict(mode="planning",environment="physical",ready=True,connected=True,research_binding=1,
                   recovery_required=False,busy=False,execution_recovery=dict(state="ready",home_hold=True))
    return request,grant,failed,backend


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['ok','wrong_task','wrong_receipt','stale','no_claim','unknown','changed','newer'])
async def test_scoped_removal_start(monkeypatch,change):
    req,g,r,b=fixture()
    rows=[r]
    if change=='wrong_task':req['mtc_task']['task_id']='other'
    if change=='wrong_receipt':r['platen_return_review']='d'*64
    if change=='stale':del b['execution_recovery']['home_hold']
    if change=='unknown':r['status']='UNKNOWN'
    if change=='newer':rows.insert(0,dict(r,id='1'*32))
    posts=[]
    async def http(method,path,target,data=None):
        assert target=='physical'
        if method=='POST':
            assert path=='/runs' and data['scene_retry']==g
            posts.append(data)
            return dict(r,id="d"*32,status='STARTING',retry_of=g['source'],retry_approval=g['approval'])
        if path=='/status':return dict(backend=b)
        if path=='/runs':return dict(runs=rows)
        assert path=='/runs/'+g['source']
        return r
    monkeypatch.setattr(bridge,'_request',http)
    monkeypatch.setattr(bridge,'reviewed_removal',AsyncMock(return_value=True))
    if change=='no_claim':
        with pytest.raises(ValueError):
            await bridge._call('start',req)
    else:
        with bridge.scene_scope(g,deepcopy(req)):
            if change=='ok':
                result=await bridge._call('start',req)
                assert result['retry_of']==g['source'] and result['robot_run_id']!=r['id']
                with pytest.raises(ValueError):
                    await bridge._call('start',req)
            else:
                if change=='changed':req['research']['print_job_id']='11'
                with pytest.raises(ValueError):
                    await bridge._call('start',req)
    assert len(posts)==int(change=='ok')


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['ok','attached','busy','no_home','old','different','unknown'])
async def test_platen_return_checks_same_console_and_position(monkeypatch, change):
    req,g,r,b=fixture()
    state=NS(run_metadata=dict(mtc_clear_execution=dict(receipt=dict(ok=True,**bridge.receipt(r)))))
    rows=[r]
    if change=='no_home':del b['execution_recovery']['home_hold']
    if change=='busy':b['busy']=True
    if change=='attached':b['attachment']={'object':'piece'}
    if change=='old':rows.insert(0,dict(r,id='1'*32))
    if change=='different':r['revision']+=1
    if change=='unknown':r['status']='UNKNOWN'
    async def http(method,path,target):
        assert method=="GET" and target=="physical"
        if path=='/status':return dict(backend=b)
        if path=='/runs':return dict(runs=rows)
        return r
    monkeypatch.setattr(bridge,'_request',http)
    if change=='ok':
        assert await pr.robot_check(state,g)==g['platen_return_review']
    else:
        with pytest.raises(ValueError):
            await pr.robot_check(state,g)


@pytest.fixture(autouse=True)
def fresh_workcell(monkeypatch):
    """These tests model a working physical cell with a live QM100T."""
    from device_bridges.lerobot import live_platen
    monkeypatch.setattr(live_platen, "observe", lambda provider: {"ready": True})
