from copy import deepcopy
import json

import pytest

from agents.core.orchestrator.experiment_route import ExperimentRouteProposal, amendment_operations
from agents.core.orchestrator.route_amendment import AmendmentResponse, amendment_request, apply_amendment
from app.plan_obligations import plan_obligations
from graphs.agent_route_preview import compile_agent_route
from orchestrator.approval_binding import fingerprint
from tests.unit.test_measured import example
from tests.unit.test_primary_planning_backend import planning_clients


def conflict():
    initial, scope, table, response, _, _ = example('en')
    raw = json.loads(initial.provider_text)
    raw['steps'].insert(-2, {'stage':'tune', 'purpose':'Recommend from new evidence'})
    request = 'Choose the next geometry only after a valid new measurement.'
    initial = ExperimentRouteProposal.from_reply('original', response(raw), inputs=scope,
        author_scope_digest=fingerprint({'request':request, 'inputs':scope}))
    findings = [*plan_obligations(scope, initial.candidate.model_dump(exclude_none=True)),
                {'code':'invalid_graph', 'detail':'Two visits require different successors without a signal.', 'evidence':['steps'] }]
    packet, _ = amendment_request(request, scope, initial, findings)
    steps = deepcopy(raw['steps']); steps.pop(-3); steps[1]['operation']='sample'
    table['audit']={'fallback':{'target':'failed','when':'decision:error','position':2,'reason':'Hold'},
        'cases':[{'target':'tune','when':'decision:continue','reason':'Acquire from new evidence'},
                 {'target':'end','when':'decision:stop','reason':'Finish'}]}
    body={'kind':'amend','changes':[{'op':'replace_execution_plan','value':{'steps':steps,'outbound':table}}]}
    return initial, scope, packet, response, body


def test_incompatible_itinerary_can_be_reauthored_without_inventing_predicates():
    initial, scope, packet, response, body=conflict()
    operations={r['properties']['op']['const'] for r in amendment_operations(packet['response_schema'])}
    assert 'replace_execution_plan' in operations and 'replace_routes' not in operations
    assert 'source_decisions' not in packet and packet['itinerary_conflict']
    result=apply_amendment(initial,scope,AmendmentResponse.from_reply(packet,response(body)))
    assert result.protocol == initial.candidate.protocol
    assert result.design_basis == initial.candidate.design_basis
    assert {s.stage for s in result.steps} == {s.stage for s in initial.candidate.steps}
    assert not plan_obligations(scope,result.model_dump(exclude_none=True))
    compiled=compile_agent_route(result,scope)
    assert compiled['compiler']=='langgraph.StateGraph' and not compiled['execution_enabled']
    assert initial.candidate.steps[-3].stage=='tune'


@pytest.mark.parametrize('mutation',['drop_owner','unknown_signal','missing_hop','foreign_scope','old_index','omit_required_replan'])
def test_reauthoring_keeps_scope_and_cannot_bypass_validation(mutation):
    initial,scope,packet,response,body=conflict()
    value=body['changes'][0]['value']
    if mutation=='drop_owner': value['steps']=[r for r in value['steps'] if r['stage']!='measure'];value['outbound'].pop('measure')
    if mutation=='unknown_signal': value['outbound']['tune']['cases']=[{'when':'invented:true','target':'audit','reason':'invented'}]
    if mutation=='missing_hop': value['outbound']['tune']['fallback']['target']='audit'
    if mutation=='old_index':body['changes'].append({'op':'set_step_purpose','index':1,'value':'Overwrite new visit'})
    if mutation=='omit_required_replan':body['changes']=[{'op':'set_summary','value':'Pretend to be repaired'}]
    amendment=AmendmentResponse.from_reply(packet,response(body)) if mutation!='omit_required_replan' else None
    if mutation=='foreign_scope':scope={**scope,'new_constraint':True}
    with pytest.raises(ValueError):
        amendment=amendment or AmendmentResponse.from_reply(packet,response(body))
        apply_amendment(initial,scope,amendment)


def test_conflict_can_ask_instead_of_rewriting_a_route():
    initial,scope,packet,response,_=conflict()
    body={'kind':'clarify','question':'Which observed outcome distinguishes the two visits?','changes':[]}
    result=apply_amendment(initial,scope,AmendmentResponse.from_reply(packet,response(body)))
    assert result.kind=='clarify' and not result.steps


@pytest.mark.asyncio
async def test_review_pipeline_gives_author_one_scoped_correction_opportunity(monkeypatch):
    from app.inverse_route import _review_with_author
    initial,scope,packet,response,_=conflict()
    calls=[]
    async def propose(*a,**kw):return initial
    async def amend(*a,**kw):
        p,_=amendment_request(kw['request'],kw['inputs'],kw['initial'],kw['findings'])
        calls.append(p)
        return AmendmentResponse.from_reply(p,response({'kind':'clarify','changes':[],
            'question':'Which observation distinguishes the two visits?'}))
    findings=packet['findings']
    monkeypatch.setattr('app.inverse_route._review_attempt',lambda candidate,_:(None,[],findings if candidate.kind=='plan' else []))
    _,result,_,_,trace=await _review_with_author(propose,amend,None,packet['request'],scope,None,None,20,lambda:None)
    assert len(calls)==1 and result.kind=='clarify'
    assert trace['amendment_outcome']=='applied' and trace['status']=='clarify'
    assert 'unconfirmed' not in str(trace)


@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['known_invalid','transport_unknown','foreign_provider','invalid_twice'])
async def test_only_known_semantic_rejection_gets_one_bounded_correction(failure):
    from types import SimpleNamespace
    from agents.core.orchestrator.agent import OrchestratorAgent
    initial,scope,packet,response,body=conflict()
    bad=deepcopy(body)
    bad['changes'][0]['value']['outbound']['tune']['fallback']['target']='audit'
    calls=[]
    async def complete(*a,**kw):
        p=json.loads(a[1]);calls.append(p)
        if failure=='transport_unknown': raise OSError('Unknown transport result')
        answer=response(bad if len(calls)==1 or failure=='invalid_twice' else body)
        if failure=='foreign_provider':answer.raw['ax4lab_delivery']['endpoint']='foreign'
        return answer
    args=dict(request=packet['request'],inputs=scope,initial=initial,findings=packet['findings'],timeout_s=30)
    if failure=='known_invalid':
        amendment=await OrchestratorAgent().amend_experiment_route(SimpleNamespace(complete=complete),**args)
        result=apply_amendment(initial,scope,amendment)
        assert compile_agent_route(result,scope)['execution_enabled'] is False
        assert len(calls)==2 and calls[1]['rejected_amendment']['findings']
        assert amendment.correction['provider_text_sha256']
        assert amendment.correction['findings']==calls[1]['rejected_amendment']['findings']
    else:
        with pytest.raises((ValueError,OSError)):
            await OrchestratorAgent().amend_experiment_route(SimpleNamespace(complete=complete),**args)
        assert len(calls)==(2 if failure=='invalid_twice' else 1)


def test_independent_planning_can_select_registered_operations_without_readiness():
    from agents.core.orchestrator.experiment_route import author_response_schema, route_inference_packet
    _,scope,_,_,_,_=example('en')
    schema=author_response_schema(scope).schema
    wire=json.dumps(schema['$defs']['Step']['properties']['operation'])
    assert 'sample' in wire and 'fit' in wire
    assert schema['properties']['equipment_bindings']=={'const':[]}
    prompt=route_inference_packet('Design only',scope)
    assert "Omit a step or endpoint operation unless" not in prompt['instruction']
    # Legacy route selection keeps its existing admission vocabulary.
    scope.pop('source_policy')
    assert author_response_schema(scope).schema['$defs']['Step']['properties']['operation']=={'type':'null'}


@pytest.mark.parametrize('status',[None,'stale','blocked','ready'])
def test_unknown_readiness_stays_visible_and_held_in_actual_scientific_review(monkeypatch,status):
    from agents.core.orchestrator.experiment_route import InferredRoute
    from app.inverse_route import _scientific_review
    initial,scope,_,_,_,_=example('en')
    raw=initial.candidate.model_dump(exclude_none=True);raw['steps'][1]['operation']='sample'
    candidate=InferredRoute.model_validate(raw)
    graph={'nodes':[{'id':step.stage} for step in candidate.steps]}
    context={'graphs':[{'stages':{s.stage:{'owner':s.stage+'_agent','label':s.stage} for s in candidate.steps}}],
             'owner_reports':{},'objective':None}
    if status:context['owner_reports']['tune_agent']={'sample':{'status':status,'source':'recorded_owner'}}
    draft={'inverse_design':{}}
    monkeypatch.setattr('app.inverse_route.review_protocol',lambda *a,**kw:({},[]))
    _scientific_review(candidate,graph,{},context,draft,None,scope,None)
    stage=next(s for s in draft['stages'] if s['stage']=='tune')
    assert stage['operation']=='sample' and stage['reported_status']==(status or 'unknown')
    assert bool(draft['protocol_holds']) == (status!='ready')
    assert 'approved' not in draft


@pytest.mark.asyncio
@pytest.mark.parametrize('unknown',[False,True])
async def test_received_initial_table_error_is_corrected_without_replaying_unknown_transport(unknown):
    from types import SimpleNamespace
    from agents.core.orchestrator.agent import OrchestratorAgent
    initial,scope,_,response,_,_=example('en')
    original=json.loads(initial.provider_text)
    invalid=deepcopy(original)
    invalid['graph_edit']['extra_stages']=[{'stage':'design','purpose':'Duplicate authored stage'}]
    calls=[]
    async def complete(*a,**kw):
        calls.append(json.loads(a[1]))
        if unknown:raise OSError('Unknown result')
        return response(invalid if len(calls)==1 else original)
    agent=OrchestratorAgent()
    if unknown:
        with pytest.raises(OSError):
            await agent.propose_experiment_route(SimpleNamespace(complete=complete),request='Design only',inputs=scope,timeout_s=30)
        assert len(calls)==1
    else:
        result=await agent.propose_experiment_route(SimpleNamespace(complete=complete),request='Design only',inputs=scope,timeout_s=30)
        assert len(calls)==2 and calls[1]['rejected_proposal']['response']==invalid
        assert result.candidate==initial.candidate and result.correction['provider_text_sha256']


@pytest.mark.asyncio
@pytest.mark.parametrize('provider',['vllm','openai'])
@pytest.mark.parametrize('operation,budget',[('replace_routes',2304),('replace_execution_plan',4096)])
async def test_complete_replan_gets_bounded_author_budget(planning_clients,provider,operation,budget):
    from agents.base_agent import primary_planning_backend
    from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema
    from backends.prompt_registry import PlanningPurpose
    ctx,calls,_=planning_clients
    grammar=InverseRouteResponseSchema({'type':'object','properties':{'changes':{'type':'array',
        'items':{'anyOf':[{'type':'object','properties':{'op':{'const':operation}}}]}}}})
    with primary_planning_backend(provider):
        await ctx.complete('orchestrator_plan','{"operation":"amend_experiment_graph"}',
            owner='orchestrator_agent',planning_purpose=PlanningPurpose.ROUTE_AMENDMENT,inverse_route_schema=grammar)
    assert len(calls)==1
    body=calls[0][2]
    assert body.get('max_tokens',body.get('max_completion_tokens'))==budget
