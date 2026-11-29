from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import pytest

from graphs.schema import GraphConfig, GraphNode, GraphEdge
from agents.core.orchestrator.experiment_route import InferredRoute
from orchestrator.approval_binding import fingerprint, graph_config_digest


def fixture():
    stages=['idle','analysis','guardian','complete','error']
    handlers={'idle':'runtime.idle','analysis':'agent.analysis_agent','guardian':'agent.guardian_agent',
              'complete':'runtime.terminal','error':'runtime.terminal'}
    nodes=[GraphNode(id='dispatch',label='dispatch',kind='runtime',handler='runtime.dispatch'),GraphNode(id='step_complete',label='finish',kind='runtime',handler='runtime.step_complete')]
    nodes += [GraphNode(id=s,label=s,handler=handlers[s],stage=s,module_id=('modules/'+s if s in ('analysis','guardian') else None),kind='agent' if s in ('analysis','guardian') else 'runtime') for s in stages]
    edges=[GraphEdge(source='dispatch',target=s,condition=s) for s in stages]
    edges += [GraphEdge(source=s,target='step_complete') for s in stages]
    base=GraphConfig(id='synthetic_contract',name='Synthetic installed contract',entry_node='dispatch',nodes=nodes,
         edges=edges,stage_dispatch={s:s for s in stages},metadata={'safety':{'guardian_required':True}})
    caps={'analysis':{'operations':[],'predicates':[]},'guardian':{'operations':[],
          'predicates':['guardian_decision:continue','guardian_decision:stop','guardian_decision:error']}}
    inputs={'source_policy':'operator_and_current_capabilities','capabilities':caps,
            'roles':dict(entry='idle',guard='guardian',success='complete',failure='error')}
    rows=[('idle','analysis',None,True),('analysis','guardian',None,True),
          ('guardian','complete','guardian_decision:stop',False),
          ('guardian','analysis','guardian_decision:continue',False),
          ('guardian','error','guardian_decision:error',True)]
    actions=[dict(op='add_node',stage='analysis',purpose='Analyze supplied synthetic evidence')]
    actions += [dict(op='connect',source=a,target=b,when=c,default_route=d,reason='Synthetic explicit route') for a,b,c,d in rows]
    candidate=InferredRoute.model_validate(dict(kind='plan',language='en',summary='Offline review only',
        steps=[dict(stage=s,purpose=s) for s in stages[:-1]],
        protocol=dict(question='Compare two recorded values',factors=[],comparison='Fixed evidence',
            endpoints=[dict(metric='peak_force',unit='N',stage='analysis')],sampling='No new sampling',replicates=1,limitations=['Synthetic']),
        graph_edit=dict(title='Authored synthetic review',actions=actions)))
    return base,candidate,inputs


def bind(base=None,candidate=None,inputs=None,scope='review-a'):
    from graphs.authored_binding import materialize_review
    b,c,i=fixture()
    return materialize_review(base or b,candidate or c,inputs or i,review_digest=fingerprint(scope),
                              agent_names=['analysis_agent','guardian_agent'],module_ids={'analysis','guardian'})


def test_authored_native_definition_keeps_exact_edges_and_handlers_without_activation():
    base,candidate,inputs=fixture();before=base.model_dump()
    out=bind(base,candidate,inputs);g=GraphConfig.model_validate(out['graph'])
    assert base.model_dump()==before
    assert out['status']=='compiled_not_activated' and out['execution_enabled'] is False
    assert out['binding']['program_digest']==fingerprint(candidate.graph_edit.model_dump(exclude_none=True))
    assert out['graph_digest']==graph_config_digest(g)
    assert g.metadata['safety']==base.metadata['safety']
    assert [(n.id,n.handler,n.module_id) for n in g.nodes]==[(n.id,n.handler,n.module_id) for n in base.nodes]
    assert g.next_stage('guardian',guardian_decision='stop')=='complete'
    assert g.next_stage('guardian',guardian_decision='continue')=='analysis'
    assert g.next_stage('guardian',guardian_decision='')=='error'
    assert [(x['source'],x['target']) for x in out['authored_edges']]==[(a.source,a.target) for a in candidate.graph_edit.actions if a.op=='connect']


@pytest.mark.parametrize('mutation',['unknown_handler','missing_owner','module_change','unknown_predicate','operation','bypass_guard'])
def test_no_unbound_or_unregistered_execution_is_reported_as_ready(mutation):
    b,c,i=fixture()
    if mutation=='unknown_handler':b.nodes[3].handler='agent.unregistered'
    elif mutation=='missing_owner':b.stage_dispatch.pop('analysis')
    elif mutation=='module_change':b.nodes[3].module_id='modules/not-installed'
    elif mutation=='unknown_predicate':c.graph_edit.actions[-1].when='invented:pass'
    elif mutation=='operation':c.steps[1].operation='numerical_fit';i['capabilities']['analysis']['operations']=['numerical_fit']
    elif mutation=='bypass_guard':c.graph_edit.actions[2].target='complete'
    if mutation=='operation':
        out=bind(b,c,i)
        assert out['operation_holds'] and out['execution_enabled'] is False
    else:
        with pytest.raises(ValueError):bind(b,c,i)


@pytest.mark.asyncio
async def test_native_dispatch_and_existing_approval_bind_exact_review_after_checkpoint_restore(tmp_path):
    from graphs.compiler import ATRLangGraphCompiler
    from graphs.registry import HandlerRegistry
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    from orchestrator.state import OrchestratorState,Stage,AgentRuntimeStatus
    from app.controller import MainController
    state=OrchestratorState(run_id='fixture-run',experiment_id='fixture-specimen');state.stage=Stage.ANALYSIS
    config=GraphConfig.model_validate(bind()['graph']); calls=[];events=[]
    loop=object.__new__(LangGraphRunLoop)
    loop._state=state;loop._graph_config=config;loop._module_configs={};loop._owner_module_configs={}
    async def emit(**data):events.append(data)
    loop._emit=emit
    controller=object.__new__(MainController);controller._state=state
    controller._new_execution_run_loop=lambda **kw:loop
    controller._active_safety_sources=lambda:set()
    status=AgentRuntimeStatus();module={'module_id':'analysis','safety':{'requires_human_approval':True}}
    async def recorded(runtime_state):
        if await loop._module_approval_ready(stage=Stage.ANALYSIS,agent_name='analysis_agent',module_runtime=module,status=status):
            calls.append({'handler':'agent.analysis_agent','review':config.metadata['authored_review']['review_digest']})
            state.stage=Stage.GUARDIAN
        return {'state':state}
    async def passthrough(runtime_state):return runtime_state
    registry=HandlerRegistry()
    for handler in config.handler_ids:registry.register(handler,recorded if handler=='agent.analysis_agent' else passthrough)
    compiled=ATRLangGraphCompiler(config,registry,module_ids={'analysis','guardian'}).compile()
    await compiled.ainvoke({'state':state});assert calls==[] and len(events)==1
    gate=next(iter(state.run_metadata['runtime_approvals'].values()))
    assert gate['binding']['graph_digest']==graph_config_digest(config)
    p=tmp_path/'checkpoint.json';p.write_text(state.model_dump_json())
    restored=OrchestratorState.model_validate_json(p.read_text());loop._state=state=restored;controller._state=restored
    approved=controller.apply_runtime_approval_resolution(approval_id=gate['approval_id'],decision='approved')
    assert approved['matched']
    await compiled.ainvoke({'state':state});assert len(calls)==1
    await compiled.ainvoke({'state':state});assert len(calls)==1
    # A new reviewed scope changes the actual native graph digest; the old gate cannot release it.
    state.stage=Stage.ANALYSIS;config2=GraphConfig.model_validate(bind(scope='review-b')['graph'])
    loop._graph_config=config2
    assert not await loop._module_approval_ready(stage=Stage.ANALYSIS,agent_name='analysis_agent',module_runtime=module,status=status)
    assert len(calls)==1


def test_initial_sampling_describes_actual_preparation_not_a_standalone_bo_stage():
    from app.inverse_authoring import _phase_contracts
    from agents.core.orchestrator.experiment_route import author_response_schema, validate_owned_operations
    from graphs.planning_ports import stage_operations
    import yaml
    module=yaml.safe_load(Path('graphs/modules/bo/module.yaml').read_text())['module']
    phases=_phase_contracts(module['io_contract']['phase_contracts'], ['lhs_initial_design','botorch_candidate_selection'])
    assert phases['initial_design']['invocation']=={'kind':'stage_preparation','stage':'design'}
    caps={'bo':{'operations':['lhs_initial_design','botorch_candidate_selection'],'phase_contracts':phases}}
    assert stage_operations('bo',caps)==['botorch_candidate_selection']
    _,c,i=fixture();i['capabilities'].update(caps)
    c.steps[1].stage='bo';c.steps[1].operation='lhs_initial_design'
    with pytest.raises(ValueError,match='preparation'):validate_owned_operations(c,i)
    # An ordinary catalog with no invocation metadata retains its existing operation vocabulary.
    assert stage_operations('generic',{'generic':{'operations':['sample']}})==['sample']


@pytest.mark.parametrize('bad',[{'kind':'shell','stage':'design'},{'kind':'stage_preparation','stage':'../device'},
                                {'kind':'stage_preparation','stage':'design','command':'run'}])
def test_invocation_metadata_cannot_declare_arbitrary_execution(bad):
    from app.inverse_authoring import _phase_contracts
    row={'operation':'sample','purpose':'sample_unobserved_parameter_point','requires':['parameter_space'],
         'produces':['sample.v1'],'invocation':bad}
    with pytest.raises(ValueError):_phase_contracts({'initial':row},['sample'])


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_existing_editor_api_returns_sealed_native_definition_and_rejects_stale_review(monkeypatch):
    import httpx
    from app import main, route_authoring, inverse_route, planning_dialogue
    from graphs.agent_route_preview import compile_agent_route
    from orchestrator.state import OrchestratorState
    b,c,i=fixture();env={'synthetic_inventory':True};scope=fingerprint(env)
    record={'author_agent':'orchestrator_agent','program':c.graph_edit.model_dump(exclude_none=True),
            'program_digest':fingerprint(c.graph_edit.model_dump(exclude_none=True)),
            'proposed_itinerary':[s.model_dump(exclude_none=True) for s in c.steps],
            'proposed_protocol':c.protocol.model_dump(exclude_none=True),
            'response_digest':fingerprint(c.model_dump(exclude_none=True))}
    draft={'kind':'plan','language':c.language,'summary':c.summary,'model':'recorded-fixture',
           'run_id':'fixture-run','session_id':'fixture-session','revision':1,'setup_revision':0,
           'environment':scope,'authored_graph':compile_agent_route(c,i),'inverse_design':record}
    draft['digest']=fingerprint(draft)
    pending={'purpose':'route_design','request':{'draft':draft}}
    owner=SimpleNamespace(_planning_session_id='fixture-session',_run_task=None,
           _state=OrchestratorState(run_id='fixture-run',experiment_id='fixture-specimen'),
           _planning_handoff_active=lambda:False,_test_scenario=SimpleNamespace(active=False),
           _planning_pending_request=lambda:pending,_active_graph_config=lambda:b,
           _setup_store=lambda:SimpleNamespace(revision=lambda:0),
           _paths=SimpleNamespace(runtime_root=Path.cwd()),
           _deps=SimpleNamespace(orchestrator_agent_name='orchestrator_agent',agent_registry=SimpleNamespace(
               names=lambda:['analysis_agent','guardian_agent','orchestrator_agent'],
               active_names=lambda:['analysis_agent','guardian_agent','orchestrator_agent'])))
    monkeypatch.setattr(main,'controller',owner)
    # Only inventory/readiness is supplied by this fixture. The real API, draft seals,
    # effective-document reconstruction, native compiler and scope rejection remain active.
    monkeypatch.setattr(route_authoring,'inventory',lambda *a,**kw:({b.id:b},env,[]))
    monkeypatch.setattr(inverse_route,'verify_scope',lambda *a,**kw:i)
    monkeypatch.setattr(planning_dialogue,'dialogue_for',lambda c:SimpleNamespace(values=lambda:{}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
        url='/api/planning/route-design/ide'
        result=await client.get(url,params={'session_id':'fixture-session','route_review':draft['digest']})
        assert result.status_code==200,result.text[:400]
        data=result.json();assert data['native_binding']['status']=='compiled_not_activated',data['native_binding']
        assert data['native_binding']['binding']['review_digest']==draft['digest']
        assert not data['native_binding']['execution_enabled'] and result.headers['cache-control']=='no-store'
        foreign=await client.get(url,params={'session_id':'foreign','route_review':draft['digest']})
        stale=await client.get(url,params={'session_id':'fixture-session','route_review':'f'*64})
        assert foreign.status_code==stale.status_code==409
        draft['summary']='Unsealed change'
        altered=await client.get(url,params={'session_id':'fixture-session','route_review':draft['digest']})
        assert altered.status_code==409
    assert not owner._state.run_metadata.get('runtime_approvals') and owner._run_task is None


@pytest.mark.usefixtures('handoff_no_external')
def test_installed_runtime_handlers_accept_explicit_synthetic_contract_fixture():
    from app import main, route_authoring
    from app.inverse_authoring import blind_context
    from app.inverse_match import registered_decisions
    from graphs.review_catalog import module_ids
    from graphs.authored_binding import materialize_review
    from graphs.review_branch_evidence import _coexisting
    owner=main.controller
    configs,context,_=route_authoring.inventory(owner,include_studies=False)
    base=configs['atr_closed_loop']
    inputs=blind_context(owner._paths.runtime_root,owner._deps.agent_registry,context,setup={})
    inputs['source_policy']='operator_and_current_capabilities'
    # This is a compiler parity fixture, NOT model-authored planning evidence.
    selected=set(base.stage_dispatch)-set(inputs['roles'].values())
    actions=[dict(op='add_node',stage=s,purpose='Installed compiler parity fixture') for s in sorted(selected)]
    decisions=list(registered_decisions(base))
    actions += [dict(op='connect',source=a,target=b,when=condition or None,default_route=default,
                     reason='Explicit fixture connection') for a,b,condition,default in decisions]
    walk=['idle']
    while walk[-1]!='guardian':
        assert len(walk)<32
        walk.append(base.transitions[walk[-1]])
    walk.append('complete')
    _,candidate,_=fixture()
    from graphs.agent_edits import GraphEditProgram
    from agents.core.orchestrator.experiment_route import Step
    candidate.steps=[Step(stage=s,purpose='Fixture visit') for s in walk]
    candidate.graph_edit=GraphEditProgram(title='Installed contract fixture',actions=actions)
    before=graph_config_digest(base)
    out=materialize_review(base,candidate,inputs,review_digest=fingerprint('installed fixture'),
          agent_names=owner._deps.agent_registry.names(),module_ids=module_ids(owner._paths.runtime_root/'graphs/modules'))
    assert out['status']=='compiled_not_activated' and not out['operation_holds']
    assert before==graph_config_digest(base)
    generated=GraphConfig.model_validate(out['graph'])
    assert list(registered_decisions(generated))==decisions
    for source,_,signal,_ in decisions:
        observed=_coexisting(signal,signal) if signal else {}
        guardian=observed.get('guardian_decision','')
        assert generated.next_stage(source,guardian_decision=guardian,state_metadata=observed)==base.next_stage(
            source,guardian_decision=guardian,state_metadata=observed)
