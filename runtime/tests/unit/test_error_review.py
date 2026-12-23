"""Error owners may propose typed recovery, never authorize a physical command."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import json
import pytest

from agents.core.orchestrator import error_recovery as er, source_check as edits
from backends.tool_calling import LLMToolCall
from orchestrator.state import Mode, OrchestratorState, Stage
from orchestrator.supervisor import build_orchestrator_followup


def setup():
    s=OrchestratorState(run_id="run",experiment_id="exp",mode=Mode.LIVE,stage=Stage.ANALYSIS,
                        current_experiment_spec={"specimen_id":"s"})
    g=dict(gate_id="gate",run_id="run",experiment_id="exp",loop_id=0,agent='analysis_agent',
           phase='post',decision='block',stage='analysis',reason_code='AGENT_RESULT_FAILED',
           alarms=[dict(source_path='payload',reason_code='AGENT_RESULT_FAILED')],
           audit_log=dict(agent_attempt=dict(work_id='work',attempt_id='first')))
    s.run_metadata["guardian_gates"]=[g]
    return s,g


def mock(action, **extra):
    call=LLMToolCall('local-call','route_failure',json.dumps(dict(action=action,diagnosis='check',**extra)))
    return NS(complete=AsyncMock(return_value=NS(raw={},tool_calls=[call],model='test')))


@pytest.mark.asyncio
async def test_unfamiliar_software_error_and_duplicate():
    s,g=setup()
    assert er.retryable(s,g,{})
    ctx=mock('retry_owner')
    first=await er.review(ctx,s,g,retry_allowed=True)
    assert first['status']=='reviewed'
    assert await er.review(ctx,s,g,retry_allowed=True) is first
    ctx.complete.assert_awaited_once()
    assert first["action"]=='retry_owner' and first['evidence']['owner']=='analysis_agent'


@pytest.mark.parametrize('change',['stop','safe','alarm','other','device','operator','effect'])
def test_not_a_free_retry(change):
    s,g=setup()
    if change=='stop': s.stop_requested=True
    if change=='safe':g['decision']='safe_stop'
    if change=='alarm':g['alarms'].append(dict(source_path='payload',reason_code='COLLISION'))
    if change=='other':s.run_metadata['guardian_gates'].append(dict(g,gate_id='other'))
    if change=='device':s.stage=Stage.MANIPULATION;g['stage']='manipulation'
    if change=='effect':s.run_metadata['tool_call_records']=[dict(stage='analysis',loop_id=0,status='requested')]
    assert not er.retryable(s,g,dict(pending_operator_input=change=='operator'))


@pytest.mark.asyncio
async def test_invented_retry_or_scope_change_is_rejected():
    s,g=setup()
    first=await er.review(mock('reobserve'),s,g)
    assert first['status']=='unavailable' and 'action' not in first
    ctx=mock('reconcile')
    response=ctx.complete.return_value
    async def stale(*a,**kw):
        s.loop_count+=1
        return response
    ctx.complete.side_effect=stale
    assert (await er.review(ctx,s,dict(g,gate_id='next')))['status']=='superseded'


@pytest.mark.asyncio
async def test_agent_cannot_clear_a_gate():
    s,g=setup()
    for decision in ('safe_stop','require_human_approval'):
        ctx=mock('retry_owner')
        assert not await er.review(ctx,s,dict(g,decision=decision))
        ctx.complete.assert_not_called()
    old=deepcopy(g)
    assert (await er.review(mock('reconcile',clear=True),s,g))['status']=='unavailable'
    assert g==old


def test_failed_transfer_followup_never_recommends_equipment():
    s,g=setup()
    data=dict(manipulation=dict(handoff_status='blocked',completion_status='not_complete'))
    f=build_orchestrator_followup(state=s,stage=Stage.MANIPULATION,trigger='guardian_post_gate_block',
         payload=data,next_stage=Stage.GUARDIAN,guardian_context=g)
    assert 'Equipment' not in f['recommendation']


@pytest.mark.asyncio
async def test_run_local_repair_reverted_and_different_math_rejected(tmp_path,monkeypatch):
    import shutil
    if not shutil.which('bwrap'):pytest.skip('isolated evaluator unavailable')
    monkeypatch.setattr(edits,'ROOT',tmp_path)
    path=tmp_path/'agents/analysis/helper.py'
    path.parent.mkdir(parents=True)
    path.write_text("def total(values):\n    return sum(valuse)\n")
    ns={}
    exec(compile(path.read_text(),str(path),'exec'),ns)
    with pytest.raises(NameError) as err: ns["total"]([2,3])
    frame=edits.source_frame(err.value)
    patch=edits.check(frame,"return sum(values)")
    assert patch["status"]=="replay_passed" and not patch["applied_to_live"]
    assert not edits.verified_binding(err.value,frame,dict(patch,replacement="return 5"),'analysis')
    assert not edits.verified_binding(err.value,frame,patch,'equipment')
    binding=edits.verified_binding(err.value,frame,patch,'analysis')
    async def run(*args):return ns["total"]([2,3])
    assert await edits.run_with_binding(NS(run=run),None,None,(*binding,dict(patch=patch)))==5
    assert patch["applied_to_live"] and ns['total'] is binding[1]
    with pytest.raises(ValueError): edits.check(frame,'return open("other")')


@pytest.mark.asyncio
async def test_workcell_reports_owner_before_admission_without_inventing_a_guardian_block():
    state, _ = setup()
    state.stage = Stage.MANIPULATION
    state.run_metadata["workcell"] = {
        "id": "current", "status": "held", "reason": "WORKCELL_OCCUPIED", "run_id": "run",
        "specimen_id": "s", "stage": "manipulation", "loop_id": 0}
    packet = er.workcell_failure(state, "manipulation_agent", "WORKCELL_OCCUPIED")
    result = await er.review(mock("reconcile"), state, packet)
    assert result["status"] == "reviewed" and result["offered"] == ["reconcile"]
    assert result["evidence"]["phase"] == "workcell" and result["evidence"]["owner"] == "manipulation_agent"
    assert result["evidence"]["failure"] == "WORKCELL_OCCUPIED"
    assert er.workcell_failure(state, "manipulation_agent", "other") is None
    state.run_metadata["workcell"]["loop_id"] = 1
    assert er.workcell_failure(state, "manipulation_agent", "WORKCELL_OCCUPIED") is None


@pytest.mark.asyncio
async def test_mtc_alternative_failures_are_visible_without_changing_recovery():
    state, gate = setup()
    state.stage = Stage.MANIPULATION
    gate.update(stage="manipulation", agent="manipulation_agent", reason_code="MISSING_REQUIRED_INPUT")
    state.run_metadata["mtc_clear_execution"] = dict(
        status="FAILED", robot_run_id="robot-task",
        research=dict(run_id="run", experiment_id="exp", loop_id="loop-0", specimen_id="s"),
        receipt=dict(status="FAILED", robot_run_id="robot-task",
            first_failure=dict(node="left-pickup", detail="utm_platen unavailable"),
            error="right-view: D405 IK failed"))
    item = await er.review(mock("reconcile"), state, gate)
    assert item["action"] == "reconcile" and item["status"] == "reviewed"
    assert "left-pickup" in item["diagnosis"] and "right-view" in item["diagnosis"]
    assert gate["reason_code"] == "MISSING_REQUIRED_INPUT"
    followup = build_orchestrator_followup(state=state, stage=Stage.MANIPULATION,
        trigger="guardian_post_gate_block", payload={}, next_stage=Stage.GUARDIAN, guardian_context=gate)
    assert "utm_platen unavailable" in followup["recommendation"] and "D405 IK" in followup["recommendation"]
