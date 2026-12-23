"""No hardware. The operation under review and the next stage have separate scopes."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock
import pytest
from agents.manipulation import preparation as prep, decision
from orchestrator.state import Mode, OrchestratorState, Stage


def state():
    return OrchestratorState(run_id="original",experiment_id="study",mode=Mode.LIVE,stage=Stage.MANIPULATION,
                             current_experiment_spec={"specimen_id":"one"})


def services(need):
    return dict(controller=dict(connected=True,enabled=True),
        planning=dict(connected=True,state="connected",revision_current=True,bed_revision_current=True),
        workcell=dict(connected=True),vision=dict(connected=need!="vision"),
        tasks=dict(connected=need!="tasks",status=dict(backend=dict(connected=True,research_binding=1,
            mode="planning",environment="physical",busy=need=="busy",ready=need=="ready",plan_ready=True))))


@pytest.mark.asyncio
@pytest.mark.parametrize("first,now", [("tasks","ready"),("vision","ready"),("tasks","sync")])
async def test_service_already_ready_during_model_call_needs_no_second_start(monkeypatch, first, now):
    call=Mock(side_effect=[dict(services=services(k)) for k in (first,now,"ready")])
    choice=AsyncMock(return_value=dict(status="accepted",llm_used=True,scope_valid=True))
    monkeypatch.setattr(prep,"select_manipulation_tool",choice)
    monkeypatch.setattr(prep.asyncio,"sleep",AsyncMock())
    s=state()
    await prep.ensure_ready(s,NS(tools=NS(call=call)),dict(target="physical",mode="planning"),
                            approved=True,guard=lambda:None)
    assert s.run_metadata["rs_preparation"]["phase"]=="verifying"
    assert all(c.args[0]=="lerobot.manipulation.services" for c in call.call_args_list)
    choice.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("change",["refused","stopped","busy","different","unapproved"])
async def test_change_in_scope_cannot_be_treated_as_service_success(monkeypatch,change):
    s=state()
    def select(*args):
        if change=="stopped":
            s.stop_requested=True
        return dict(status="review_required" if change=="refused" else "accepted",llm_used=True,scope_valid=True)
    monkeypatch.setattr(prep,"select_manipulation_tool",AsyncMock(side_effect=select))
    now={"busy":"busy","different":"vision"}.get(change,"ready")
    call=Mock(side_effect=[dict(services=services(k)) for k in ("tasks",now)])
    with pytest.raises(RuntimeError):
        await prep.ensure_ready(s,NS(tools=NS(call=call)),dict(target="physical",mode="planning"),
                                approved=change!="unapproved",guard=lambda:None)
    assert all(c.args[0]=="lerobot.manipulation.services" for c in call.call_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("op",["can_on","retire_offline_owner_then_can_on","planning","recover_rs_hold"])
async def test_native_scope_has_no_experiment_wide_veto(monkeypatch,op):
    captured=[]
    class Agent:
        native=True
        last_call=NS(id="one")
        def __init__(self,*args,**kwargs): pass
        def prompt_tools(self,tools): return tools
        async def complete(self,prompt,tools,*,refs,**kwargs):
            captured.append(prompt)
            key=next(iter(tools))
            return NS(model="offline",raw={},text=json.dumps(dict(
                    tool=key,arguments=tools[key],reason="matches",evidence_refs=refs)))
    monkeypatch.setattr(decision,"OwnerDecision",Agent)
    tool="recover_rs_hold" if op=="recover_rs_hold" else "prepare_rs_services"
    payload=dict(status=dict(operation=op,first_required="can" if "can" in op else op))
    result=await decision.select_manipulation_tool(state(),NS(),tool,payload)
    assert result["status"]=="accepted",result.get("error")
    text,raw=captured[0].split("\nCONTEXT:\n")
    assert "or trial resume" not in text and "or resume a run" not in text
    assert "pre-fabrication service proposal only" not in text
    assert "No homing, trajectories, transfer or disposal" not in text
    assert "orchestrator" in text.lower()
    assert set(json.loads(raw)["tools"])=={tool,"return_to_owner"}


@pytest.mark.asyncio
@pytest.mark.parametrize("ready,home,expected",[(False,False,"controller_offline"),
                                                 (True,False,"home_hold_unverified"),
                                                 (True,True,"verify_return_receipt")])
async def test_link_followup_observes_only_the_same_held_run(ready,home,expected):
    from app.run_programs import link_followup
    s=state()
    s.is_paused=True
    s.run_metadata["workcell"]=dict(run_id=s.run_id,loop_id=s.loop_count,specimen_id="one",id="step",operation="remove")
    s.current_experiment_spec["experiment_devices"]={"robot":"rebot_b601_rs"}
    rows=services("ready")
    rows["controller"]["connected"]=ready
    b=rows["tasks"]["status"]["backend"]
    b["execution_recovery"]=dict(state="ready",home_hold=home)
    provider=NS(service_status=Mock(return_value=dict(services=rows)))
    current=NS(_lerobot_bridge=lambda:NS(rebot_provider=provider))
    result=await link_followup(current,s,dict(source_session="old"),lambda:None)
    assert result["next_action"]==expected
    assert result["run_id"]==s.run_id and s.is_paused
    provider.service_status.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("verified",[True,False])
async def test_recovery_followup_validates_receipt_without_replaying(verified,monkeypatch):
    from app import run_programs as rp,platen_return
    s=state()
    s.is_paused=True
    snap=NS()
    packet={"source_session":"previous","source":"job"}
    recheck=AsyncMock(return_value="a"*64)
    if not verified:
        recheck.side_effect=ValueError("missing paired observation returns")
    monkeypatch.setattr(platen_return,"robot_check",recheck)
    observe=AsyncMock(return_value=dict(ready=True,connected=dict(controller=True),home_hold=True))
    monkeypatch.setattr(rp,"robot",observe)
    result=await rp.link_followup(snap,s,packet,lambda:None)
    recheck.assert_awaited_once_with(s,packet)
    observe.assert_awaited_once_with(snap,s,None)
    assert result["next_action"]==("review_disposal" if verified else "return_receipt_unverified")
    assert s.is_paused


@pytest.mark.asyncio
async def test_followup_does_not_cross_run_boundaries(monkeypatch):
    from app import run_programs as rp, platen_return
    review=AsyncMock()
    monkeypatch.setattr(platen_return,"robot_check",review)
    monkeypatch.setattr(rp,"robot",AsyncMock(return_value=dict(ready=True,connected=dict(controller=True),home_hold=True)))
    guard=Mock(side_effect=[None,ValueError("state changed")])
    with pytest.raises(ValueError):
        await rp.link_followup(NS(),state(),dict(source_session="old",source="id"),guard)
    review.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ok","guard","refuse","owner","inactive","missing","reading","different","busy","no_arm"])
async def test_restore_controller_transport_only(tmp_path,monkeypatch,case):
    from agents.manipulation import can_link
    from device_bridges.lerobot import hold_recovery
    from contextlib import nullcontext
    from pathlib import Path
    from app.run_programs import LinkRecovery
    from pydantic import ValidationError
    assert not LinkRecovery(version="a"*64, controller_pid=99).reconnect_feedback
    with pytest.raises(ValidationError):
        LinkRecovery(version="a"*64, controller_pid=99, reconnect_feedback="true")
    pair=dict(left="L",right="R")
    old=dict(pid=99,controller_running=False,planning_support=True,raw={},adapter_serials=pair,
             tracking=dict(left=False,right=False),fault="unplug")
    (tmp_path/'hardware-sink-status.json').write_text(json.dumps(old))
    rows=services("ready")
    rows["tasks"]["status"]["backend"]["busy"]=case=="busy"
    rows["controller"]["connected"]=False
    rows["planning"]["lifecycle"]={"phase":"ready"}
    rows["vision"]["busy"]=False
    p=Mock()
    p.paths=NS(state_root=tmp_path)
    p.can_status.return_value=dict(ready=True,pair=pair)
    p.service_status.return_value=dict(services=rows)
    m=Mock()
    m.owners.return_value=[]
    m.container_running.return_value=case!="missing"
    m.reconnect_feedback.return_value=dict(old,pid=100,controller_running=True,enabled=False,
        startup_reset_result="",hold_requested=True,manual_enable=True,
        feedback_errors={"left":"missing"} if case=="no_arm" else {})
    plan=NS(ROOT=tmp_path,RUNTIME=tmp_path,lifecycle_lock=nullcontext,Manager=Mock(return_value=m))
    plan.Manager.reconnect_feedback=True
    monkeypatch.setattr(hold_recovery,'_paths',lambda provider:(tmp_path,tmp_path))
    monkeypatch.setattr(hold_recovery,'_planning',lambda paths:plan)
    def owner(*a):
        if case=="owner" or m.reconnect_feedback.called:
            return dict(owner="registered_controller",controller_pid=100,fault="unplug",
                        joint_samples=7 if case=="no_arm" else 14)
        return dict(owner="free")
    monkeypatch.setattr(can_link.owner_status,"controller",owner)
    ctx=NS(controller=NS(_deps=NS(agent_context=NS(paths=NS(memory_root=tmp_path))),
        _execution_context_for_owner=Mock()),_lerobot_bridge=lambda:NS(rebot_provider=p),
        _plc_bridge_service=lambda:NS(status=lambda:dict(plc_layer_active=False)))
    model=AsyncMock(return_value=dict(owner="manipulation_agent",status="accepted",llm_used=True,
        scope_valid=True,call_id="c",proposal_id="p",request=dict(tool="prepare_rs_services" if case!="refuse"
        else "return_to_owner",arguments=dict(proposal_id="p"))))
    monkeypatch.setattr(can_link,"select_manipulation_tool",model)
    cell=Mock()
    monkeypatch.setattr(can_link,"Workcell",lambda root:cell)
    s=state()
    s.current_experiment_spec["experiment_devices"]={"robot":can_link.RS}
    s.is_paused=case!="inactive"
    def guard():
        if case=="guard" and model.await_count:raise ValueError("run changed")
    async def action():
        return await can_link.prepare(ctx,s,None if case=="reading" else guard,feedback=98 if case=="different" else 99)
    if case in {"reading","missing","guard","busy","different","owner"}:
        with pytest.raises(ValueError):await action()
    else:
        result=await action()
        assert result["ready"]==(case=="ok")
    assert m.reconnect_feedback.call_count==int(case in {"ok","no_arm"})
    if m.reconnect_feedback.called:
        assert model.await_args.args[3]["status"]["operation"]=="reconnect_feedback"
        cell.record_manual.assert_called_once()
        assert cell.record_manual.call_args.args[1]["feedback_complete"] == (case=="ok")
        if case=="no_arm":
            assert result["status"]=="feedback_incomplete" and not result["ready"]
    p.can_on.assert_not_called()
    p.service_action.assert_not_called()
    m.start.assert_not_called()
    m.service.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["confirming_hold", "confirming", "waiting_feedback",
                                  "handoff_required", "stop", "busy", "active", "none"])
async def test_link_recovery_waits_for_verified_services(monkeypatch,phase):
    from device_bridges.lerobot import owner_status
    from experiments.device_selection import RS
    s=state()
    s.current_experiment_spec["experiment_devices"]=dict(robot=RS)
    before=services("sync")
    before["controller"].update(interrupted=True)
    if phase=="busy":before["tasks"]["status"]["backend"]["busy"]=True
    if phase=="active":before["tasks"]["status"]["active_run"]={"id":"unconfirmed"}
    call=Mock(side_effect=[dict(services=before),dict(services=services("ready"))])
    choice=AsyncMock()
    async def link(ctx):
        if phase=="stop":s.stop_requested=True
        if phase=="none":return None
        return dict(phase=phase,restored=phase=="handoff_required",running=dict(left=0,right=7))
    monkeypatch.setattr(owner_status,"current_recovery",link)
    monkeypatch.setattr(prep,"select_manipulation_tool",choice)
    monkeypatch.setattr(prep.asyncio,"sleep",AsyncMock())
    async def go():
        await prep.ensure_ready(s,NS(tools=NS(call=call)),dict(target="physical",mode="planning"),
                                approved=True,guard=lambda:None)
    if phase in {"confirming_hold","confirming","waiting_feedback"}:
        await go()
        p=s.run_metadata["rs_preparation"]
        assert p["phase"]=="verifying" and p["link_recovery"]["restored"]
        assert call.call_count==2
    else:
        with pytest.raises(RuntimeError) as error:
            await go()
        if phase=="handoff_required":assert "오른팔 7/7" in str(error.value)
        assert call.call_count==1
    assert all(c.args[0]=="lerobot.manipulation.services" for c in call.call_args_list)
    choice.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("busy", [True,False])
async def test_feedback_reader_without_task_console_preserves_handoff_reason(monkeypatch,busy):
    from device_bridges.lerobot import owner_status
    from experiments.device_selection import RS
    s=state()
    s.current_experiment_spec["experiment_devices"]=dict(robot=RS)
    rows=services("tasks")
    rows["tasks"]=dict(connected=False,state="offline")
    rows["controller"].update(interrupted=True,enabled=False,state="disabled")
    rows["planning"].update(connected=False)
    rows["vision"].update(connected=False,busy=busy)
    call=Mock(return_value=dict(services=rows))
    query=AsyncMock(return_value=dict(phase="handoff_required",restored=True,running=dict(left=7,right=7)))
    monkeypatch.setattr(owner_status,"current_recovery",query)
    choice=AsyncMock()
    monkeypatch.setattr(prep,"select_manipulation_tool",choice)
    with pytest.raises(RuntimeError) as error:
        await prep.ensure_ready(s,NS(tools=NS(call=call)),dict(target="physical",mode="planning"),
                                approved=True,guard=lambda:None)
    if busy:
        query.assert_not_awaited()
    else:
        query.assert_awaited_once()
        assert isinstance(error.value,prep.PlanningStartupRejected)
        assert "feedback restored" in str(error.value)
        assert s.run_metadata["rs_preparation"]["link_recovery"]["running"]==dict(left=7,right=7)
    assert call.call_count==1 and call.call_args.args[0]=="lerobot.manipulation.services"
    choice.assert_not_awaited()
