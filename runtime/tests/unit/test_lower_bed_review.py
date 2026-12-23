"""A printer changed after ORC review must produce a fresh review, never execution."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from app import lower_bed_review as bed
from orchestrator.state import Mode, Stage


def example(monkeypatch,stage=Stage.COMPLETE):
    agreed=dict(goal="기존 시편 1개 압축시험",existing_specimen=True,specimen_size_mm=[50]*3)
    store=NS(number=15)
    store.revision=lambda:store.number
    state=NS(run_id="completed",mode=Mode.LIVE,stage=stage,is_paused=False)
    graph=dict(id="atr_closed_loop",version="1",transitions=[])
    def make_review(owner, inputs, admitted, *,include_route):
        assert include_route and inputs==agreed and admitted==dict(existing_specimen=True,specimen_size_mm=[50]*3)
        return dict(identity=dict(setup_revision=store.number,graph_digest="g",options_digest="o"),
            settings=dict(existing_specimen=True,specimen_size_mm=[50]*3,specimen_count=1,
                          design_stl="reference_only",start_print_on_dispatch=False),graph=deepcopy(graph))
    monkeypatch.setattr(bed,"research_review",make_review)
    pending=dict(kind="conversation",pending_id="first",purpose="run_review",description="check",
                 request=dict(agreed_inputs=agreed,review=make_review(None,agreed,
                     dict(existing_specimen=True,specimen_size_mm=[50]*3),include_route=True)))
    d=NS(session_id="session",pending=pending,test_bo_defaults={},test_policy={})
    c=NS(_state=state,_planning_session_id="session",_research_dialogue=d,_setup_store=lambda:store,
         _planning_pending_request=lambda:deepcopy(d.pending),_workcell_review=("old",100,{"schedule":{}}),
         _planning_request_lock=NS(locked=lambda:False),_planning_handoff_active=lambda:False,
         _run_starting=False,_admitting_execution=False,_run_task=None)
    d.controller=c
    preview=NS(group="printer.autoejection",scope="next_run",before=NS(target="450"),
               changes={"post_print_action":"lower_bed"},patch={"post_print_action":"lower_bed"})
    applied=dict(status="pending",revision=18,proposal_id="setting")
    values=dict(session_id="session",target="450",values=deepcopy(preview.changes))
    block=dict(topic_key="settings.printer.autoejection",agreement_status="confirmed",
               confirmed_proposal_id="setting",confirmed_values={"settings.printer.autoejection":values})
    store.snapshot=lambda:dict(revision=store.number,blocks=[block])
    return c,d,store,preview,applied,graph,values


@pytest.mark.parametrize("stage",[Stage.IDLE, Stage.COMPLETE])
def test_lower_bed_updates_only_matching_unapproved_review(monkeypatch,stage):
    c,d,store,p,r,g,v=example(monkeypatch,stage)
    prior=deepcopy(d.pending)
    held=bed.capture(c,p,15)
    assert held and d.pending==prior
    store.number=18
    assert bed.refresh(c,held,r) is True
    new=d.pending
    assert new["pending_id"]!="first" and new["purpose"]=="run_review"
    prior["pending_id"]=new["pending_id"]
    prior["request"]["review"]["identity"]["setup_revision"]=18
    assert prior==new and c._workcell_review==(None,0,{})
    assert c._state.stage==stage and not bed.refresh(c,held,r)


@pytest.mark.parametrize("change",["different_goal","stale","defaults","not_live","paused","wrong_session",
    "in_print","global","different_group","combined","auto_eject","measurement","pending_kind","wrong_owner"])
def test_not_eligible(monkeypatch,change):
    c,d,store,p,r,g,v=example(monkeypatch)
    if change=="different_goal":d.pending["request"]["agreed_inputs"]["existing_specimen"]=False
    if change=="stale":store.number=16
    if change=="defaults":d.test_bo_defaults={"lhs":2}
    if change=="not_live":c._state.mode=Mode.TEST
    if change=="paused":c._state.is_paused=True
    if change=="wrong_session":d.session_id="other"
    if change=="in_print":c._state.stage=Stage.SPECIMEN
    if change=="global":p.scope="permanent"
    if change=="different_group":p.group="printer.profile"
    if change=="combined":p.patch["bed_temperature"]=99
    if change=="auto_eject":p.changes={"post_print_action":"auto_eject"}
    if change=="measurement":d.pending["request"]["review"]["measurement_plan"]={"id":1}
    if change=="pending_kind":d.pending["kind"]="placement"
    if change=="wrong_owner":c._planning_pending_request=lambda:None
    assert not bed.capture(c,p,15)
    assert d.pending["pending_id"]=="first"


@pytest.mark.parametrize("changed",["run","session","setting","target","target_session","receipt","graph",
                                     "revision","pending","status","draft","approving","options"])
def test_old_decision_not_resurrected(monkeypatch,changed):
    c,d,store,p,r,g,v=example(monkeypatch)
    held=bed.capture(c,p,15)
    store.number=18
    if changed=="run":c._state.run_id="other"
    if changed=="session":c._planning_session_id="new"
    if changed=="setting":v["values"]["post_print_action"]="auto_eject"
    if changed=="target":v["target"]="425"
    if changed=="target_session":v["session_id"]="x"
    if changed=="receipt":r["proposal_id"]="unknown"
    if changed=="graph":g["version"]="2"
    if changed=="revision":store.number=19
    if changed=="pending":d.pending["pending_id"]="edited"
    if changed=="status":r["status"]="error"
    if changed=="draft":d.pending["request"]["agreed_inputs"]["goal"]="new"
    if changed=="approving":c._planning_request_lock.locked=lambda:True
    if changed=="options":d.pending["request"]["review"]["identity"]["options_digest"]="different"
    old=deepcopy(d.pending)
    assert not bed.refresh(c,held,r)
    assert d.pending==old


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['ok','busy','concurrent','store_unavailable','snapshot_unavailable'])
async def test_setup_result_is_preserved_and_dispatch_is_never_called(monkeypatch,case):
    from app import chat_settings
    from unittest.mock import AsyncMock
    c,d,store,preview,result,g,v=example(monkeypatch)
    c._workcell_review=('stale',100,{'schedule':{'routes':['425']}})
    c._handoff_planning_to_design=AsyncMock()
    c._planning_message_locked=AsyncMock()
    if case=='busy':c._planning_request_lock.locked=lambda:True
    async def commit(owner, setup):
        assert owner is c and setup['preview'] is preview
        if case=='store_unavailable':raise OSError('disk')
        if case=='concurrent':d.pending["pending_id"]="different"
        if case=='snapshot_unavailable':store.snapshot=Mock(side_effect=OSError('disk'))
        store.number=18
        return result
    monkeypatch.setattr(chat_settings,'confirm_settings',commit)
    cmd=dict(preview=preview,setup_revision=15)
    if case=='store_unavailable':
        with pytest.raises(OSError):
            await chat_settings._confirm_next_run(c,cmd)
    else:
        status=await chat_settings._confirm_next_run(c,cmd)
        assert status==result
    c._handoff_planning_to_design.assert_not_awaited()
    c._planning_message_locked.assert_not_awaited()
    assert d.pending['request']['review']['identity']['setup_revision']==(18 if case=='ok' else 15)


@pytest.mark.parametrize("ordered", [False, True])
def test_confirmed_lower_bed_renews_the_same_print_draft_without_copying_consent(monkeypatch, ordered):
    c, d, store, preview, applied, graph, _ = example(monkeypatch)
    agreed = dict(goal="Compare energy absorption", geometry_type="simple_cubic",
                  specimen_size_mm=[50]*3, material="PLA", max_print_time_min=300)
    if ordered:
        agreed.pop("geometry_type")
        agreed["specimen_series"] = [dict(geometry_type=name) for name in ("simple_cubic", "gyroid")]
    def render(owner, inputs, admitted, *, include_route):
        assert include_route and inputs == agreed and admitted["max_print_time_min"] == 300
        return dict(identity=dict(setup_revision=store.number, graph_digest="g", options_digest="o"),
                    settings=dict(start_print_on_dispatch=True), graph=deepcopy(graph))
    monkeypatch.setattr(bed,"research_review",render)
    d.pending["request"]=dict(agreed_inputs=agreed,review=render(c,agreed,agreed,include_route=True))
    held=bed.capture(c,preview,15)
    assert held
    store.number=18
    assert bed.refresh(c,held,applied)
    assert d.pending["pending_id"]!="first"
    assert d.pending["request"]["agreed_inputs"]==agreed and c._workcell_review==(None,0,{})
    assert d.pending["request"]["review"]["settings"]["start_print_on_dispatch"]



def test_lower_bed_refresh_preserves_origin_of_loaded_setup(monkeypatch):
    c, d, store, preview, result, _, _ = example(monkeypatch, Stage.IDLE)
    d.pending["request"]["saved_setup_id"] = "44444444-4444-4444-8444-444444444444"
    held = bed.capture(c, preview, 15)
    assert held
    store.number = 18
    assert bed.refresh(c, held, result)
    assert d.pending["request"]["saved_setup_id"] == held.pending["request"]["saved_setup_id"]
    assert d.pending["request"]["review"]["identity"]["setup_revision"] == store.revision()
    assert d.pending["pending_id"] != held.pending["pending_id"]
    assert c._workcell_review == (None, 0, {})
