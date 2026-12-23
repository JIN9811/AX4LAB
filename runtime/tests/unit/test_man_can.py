from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock
import pytest
from agents.manipulation import can_link

def sample():
    return dict(pair=dict(left='L',right='R'),ready=False,provisioned=True,error='',adapters=[
        dict(serial='R',interface='can0',up=False,state='STOPPED'),
        dict(serial='L',interface='can1',up=False,state='STOPPED')])

@pytest.mark.parametrize('case',['missing','extra','changed','setup','unqualified','stale','locked','lost','ok'])
def test_link_only_no_rebind_or_second_send(case):
    before=sample()
    p=Mock()
    p.can_status.return_value=sample()
    after=sample()
    after['ready']=True
    for item in after['adapters']:item.update(up=True,state='ERROR-ACTIVE')
    p.can_on.return_value=after
    cell=Mock()
    if case=='missing':p.can_status.return_value['adapters'].pop()
    if case=='extra':p.can_status.return_value['adapters'].append(before['adapters'][0])
    if case=='changed':p.can_status.return_value['pair']['left']='M'
    if case=='setup':p.can_status.return_value['provisioned']=False
    if case=='unqualified':p.can_status.return_value['error']='unconfigured'
    if case=='locked':
        error=RuntimeError('existing owner')
        error.not_dispatched=True
        p.can_on.side_effect=error
    if case=='lost':p.can_on.side_effect=TimeoutError()
    def guard():
        if case=='stale':raise ValueError('changed')
    if case in ('locked','lost','ok'):
        result=can_link.apply(p,cell,object(),before,guard)
        p.can_on.assert_called_once_with()
        assert result['status']=={'locked':'refused','lost':'unknown','ok':'connected'}[case]
        assert cell.record_manual.call_count==int(case!='lost')
    else:
        with pytest.raises(ValueError):can_link.apply(p,cell,object(),before,guard)
        p.can_on.assert_not_called()
    p.service_action.assert_not_called()
    p.can_save.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("case",["read","stopped","declined","approved","changed"])
async def test_link_prepare_bound_to_native_call(monkeypatch,case):
    from orchestrator.state import Mode, OrchestratorState, Stage
    s=OrchestratorState(run_id="r",experiment_id="e",mode=Mode.LIVE,stage=Stage.GUARDIAN,
        is_paused=True,current_experiment_spec={"experiment_devices":{"robot":can_link.RS},"specimen_id":"p"})
    s.stop_requested=case=="stopped"
    provider=Mock()
    provider.can_status.return_value=sample()
    provider.service_status.return_value=dict(services=dict(tasks=dict(connected=True,status=dict(backend=dict(
        busy=False,connected=True,environment="physical",mode="planning")))))
    services=NS(controller=NS(_deps=NS(agent_context=NS(paths=NS(memory_root="test"))),
        _execution_context_for_owner=Mock()), _lerobot_bridge=lambda:NS(rebot_provider=provider),
        _plc_bridge_service=lambda:NS(status=lambda:dict(plc_layer_active=False)))
    owner=AsyncMock(return_value=dict(owner="manipulation_agent",status="accepted",llm_used=True,
        scope_valid=True,call_id="call",proposal_id="key",request=dict(
        tool="return_to_owner" if case=="declined" else "prepare_rs_services",
        arguments=dict(proposal_id="wrong" if case=="changed" else "key"))))
    action=Mock(return_value=dict(status="connected"))
    monkeypatch.setattr(can_link,"select_manipulation_tool",owner)
    monkeypatch.setattr(can_link,"apply",action)
    monkeypatch.setattr(can_link,"Workcell",Mock())
    if case=="stopped":
        with pytest.raises(ValueError):
            await can_link.prepare(services,s,lambda:None)
    else:
        result=await can_link.prepare(services,s,None if case=="read" else lambda:None)
        assert result["ready"]==(case=="approved")
    assert action.call_count==int(case=="approved")
    assert owner.await_count==int(case not in ("read","stopped"))


@pytest.mark.parametrize("case",["up","swapped","feedback","active","unconfirmed","lingering","changed","ok"])
def test_disconnected_pair_owner_lifecycle_only(monkeypatch,case):
    from device_bridges.lerobot import owner_status
    from contextlib import nullcontext
    from device_bridges.lerobot import hold_recovery
    from pathlib import Path
    p,cell=Mock(),Mock()
    links=sample()
    old=dict(owner="registered_controller",controller_pid=42,joint_samples=0,fault="offline")
    end=dict(owner="free")
    if case=="up":links["adapters"][1]["up"]=True
    state=dict(pid=42,controller_running=True,hold_requested=True,planning_support=True,raw={},fault="offline",
        side_errors={"left":"lost","right":"lost"},local_trajectory=False,local_trajectories={},
        tracking={"left":False,"right":False},teaching={k:dict(phase="HOLD") for k in ("left","right")},
        commanded_velocity={k:[0.]*6 for k in ("left","right")},recovery=dict(busy=False))
    if case=="feedback":state["raw"]={"right":[1]*7}
    if case=="active":state["local_trajectory"]=True
    if case=="swapped":state["pid"]=777
    monkeypatch.setattr(owner_status,"snapshot",lambda p:state)
    monkeypatch.setattr(owner_status,"controller",Mock(side_effect=[old,old,old if case=="lingering" else end]))
    p.can_status.side_effect=[links,links,{} if case=="changed" else links]
    manager=Mock()
    manager.owners.side_effect=[[42],[]]
    if case=="unconfirmed":
        manager.stop_owner.side_effect=RuntimeError("No acknowledgement")
    root=Path.cwd()
    monkeypatch.setattr(hold_recovery,"_paths",lambda provider:(root,root))
    monkeypatch.setattr(hold_recovery,"_planning",lambda paths:NS(ROOT=root,RUNTIME=root,
        lifecycle_lock=nullcontext,Manager=lambda:manager))
    p.can_on.return_value=dict(ready=True,pair=links["pair"])
    if case in ("up","swapped","feedback","active"):
        with pytest.raises(ValueError):
            can_link.apply(p,cell,object(),links,lambda:None,retire=42)
        manager.stop_owner.assert_not_called()
    else:
        result=can_link.apply(p,cell,object(),links,lambda:None,retire=42)
        assert result["status"]==("connected" if case=="ok" else "unknown")
        assert cell.record_manual.call_count==int(case=="ok")
    p.service_action.assert_not_called()
    manager.stop.assert_not_called()
    manager.start.assert_not_called()
    assert p.can_on.call_count==int(case=="ok")
