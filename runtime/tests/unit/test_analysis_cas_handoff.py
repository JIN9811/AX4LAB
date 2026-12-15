from copy import deepcopy
import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from subprocess import Popen as IsolatedPythonProcess, PIPE

import httpx
import pytest

from orchestrator.approval_binding import fingerprint
from orchestrator.state import Stage, OrchestratorState
from virtual_cycle_fixture import sea_case, prepare_devices, receive_channel, reseal, archive
from test_approved_run_binding import request, approve


def frames(c, *, unstable=False):
    selection = dict(profile_id=c.balance_id, session_id=c.serial.status(c.balance_id)['session_id'],
                     revision=c.serial.status(c.balance_id)['saved_revision'], tolerance_kg=0.000001)
    for name, values in [('tare', [2,2,2]), ('gross', [14.5,14.5,15 if unstable else 14.5])]:
        seqs=[]
        for value in values:
            prior=c.serial.latest(c.balance_id)['measurement']['sequence']
            c.transport.queue.put(f'12:00:00 W: {value} g\n'.encode())
            end=time.monotonic()+1
            while c.serial.latest(c.balance_id)['measurement']['sequence']==prior:
                assert time.monotonic()<end
                time.sleep(.005)
            seqs.append(c.serial.latest(c.balance_id)['measurement']['sequence'])
        selection[name]=seqs
    return selection


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_mass_snapshot_uses_received_bounded_windows_without_sending(tmp_path,monkeypatch):
    c=prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    try:
        receive_channel(c)
        selected=frames(c)
        result=c.serial.mass_window(selected)
        assert result['net_kg']==pytest.approx(.0125)
        assert result['source']=='synthetic' and result['unit']=='kg'
        assert len(result['samples'])==6 and not c.transport.sent
        for change in ({'session_id':'foreign'}, {'revision':999}, {'gross':selected['tare']},
                       {'tare':selected['tare'][:1]}, {'tolerance_kg':True}, {'tolerance_kg':float('nan')}):
            with pytest.raises(ValueError): c.serial.mass_window({**selected,**change})
        with pytest.raises(ValueError): c.serial.mass_window(frames(c,unstable=True))
        assert not c.transport.sent
    finally: c.serial.shutdown()


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_finished_run_can_offer_next_setup_draft_but_cannot_restart(tmp_path,monkeypatch):
    from app import main
    from test_approved_run_binding import make_case
    c=await make_case(tmp_path,monkeypatch)
    catalog=c.owner._planning_setup_catalog(); original=catalog.describe
    # Reviewed Setup resolves the registry for the sealed graph, not the editor.
    fixture_agent = SimpleNamespace(
        setup_descriptor=lambda: catalog.describe(None, None)[0]["setup"],
        validate_setup=lambda values,state: catalog.validate("analysis_agent",values,state),
        read_setup=lambda state: catalog.readback("analysis_agent",state),
        apply_setup=catalog.apply)
    c.owner._deps.agent_registry.get = lambda name: {"analysis_agent":fixture_agent}[name]
    def describe(*args):
        rows=original(*args); rows[0]['setup']['fields'][0]['unit']='mm'; return rows
    catalog.describe=describe
    from app.inverse_route import _effective_parent
    from graphs.agent_route_preview import compile_agent_route
    candidate=_effective_parent(c.draft,'orchestrator_agent')
    c.inputs['setup']['gauge_length_mm']=24.
    c.draft['inverse_design']['inputs_digest']=fingerprint(c.inputs)
    c.draft['authored_graph']=compile_agent_route(candidate,c.inputs)
    c.draft['digest']=fingerprint({k:v for k,v in c.draft.items() if k!='digest'})
    c.owner._state.stage=Stage.COMPLETE
    c.owner._state.loop_count=1
    c.owner._state.experiment_evaluations=[{'evaluation_id':'retained'}]
    saved=c.owner._state.model_dump()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
        response=await client.post('/api/planning/setup/actions',json=dict(action='propose_reviewed',
            session_id='fixture-session',review_digest=c.draft['digest']))
        assert response.status_code==200,response.text
        assert response.json()['status']=='draft_only'
        proposal=c.store.proposal(response.json()['proposals'][0]['proposal_id'])
        assert proposal['values']=={'fixture.gauge':24.}
        assert c.owner._state.current_experiment_spec['gauge_length_mm']==20.
        assert c.owner._state.model_dump()==saved
        assert (await client.post('/api/run/start',json=request(c))).status_code==409
        assert c.owner._state.run_id=='fixture-run' and c.owner._run_task is None


def registered_cycle(c,monkeypatch,fault=""):
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    from graphs.schema import load_module_config
    from knowledge.failure_memory import FailureMemory
    from tests.unit.test_analysis_agent import _CtxStub
    from mcp_tools.experiment_tools import register_experiment_tools
    from device_bridges.windows_pyautogui.dispatch import send_once
    from experiments.disconnected_lab.provenance import virtual_utm_checkpoint
    from agents.equipment.agent import LabEquipmentAgent
    ctx=_CtxStub(tools=c.tools)
    ctx.paths=SimpleNamespace(**vars(c.owner._paths),memory_root=c.owner._deps.paths.memory_root)
    ctx.failure_memory=FailureMemory()
    register_experiment_tools(c.tools)
    c.tools.register_resource('serial.existing_owner',lambda:c.serial)
    c.owner._deps.agent_context=ctx
    c.owner._logger_bundle.logger=SimpleNamespace(_jsonl_path=c.root/'events.jsonl')
    c.owner._execution_orchestrator_settings={}
    c.owner._execution_module_configs={n:load_module_config(Path('graphs/modules')/n/'module.yaml').model_dump(mode='json') for n in ('equipment','analysis','bo','guardian')}
    c.owner._run_owner_catalog=lambda:SimpleNamespace(describe=lambda *a:[])
    async def publication(loop): return False
    c.owner._resume_design_publication=publication
    trace={'commands':[], 'handlers':[], 'results':{}}
    def export(run_id,specimen_id,height,strain):
        path=c.root/'raw.csv'
        path.write_text('Time,Load,Disp,Table\nsec,N,mm,mm\n'+''.join(f'{i},{i*5},{i/4},{i/4}\n' for i in range(37 if fault=='short_curve' else 41)))
        return path
    c.bridge._simulated_utm_export=export
    original=c.bridge._run_simulator
    def capture(payload):
        command={k:v for k,v in payload.items() if not callable(v)}
        def send(): trace['commands'].append(command);return original(payload)
        return send_once(c.tools.resource('equipment_runtime'),'virtual',c.profile_id,'local-simulator',command,send)
    monkeypatch.setattr(c.bridge,'_run_simulator',capture)
    async def emit(self,**event): c.events.append(event)
    def handler(loop,stage):
        async def execute(runtime_state):
            state=runtime_state['state'];loop._state=state
            if stage==Stage.EQUIPMENT: assert state.run_metadata['runtime_approvals']['reviewed_run']['status']=='approved'
            if stage==Stage.EQUIPMENT:
                if fault=='stale_mass':
                    with c.serial._session(c.balance_id).cv:
                        for row in c.serial._session(c.balance_id).history: row['received_at']-=120
                if fault=='invalid_unit':
                    with c.serial._session(c.balance_id).cv:
                        for row in c.serial._session(c.balance_id).history:
                            if row.get('kind')=='measurement': row['units']['weight']='PCS'
                agent=LabEquipmentAgent()
                payload=agent._base_run_payload(state)
                payload.update(agent._raw_csv_export_context(state,payload['source_stage_context']))
                payload.update(program_id='utm_compression_start_v1',sequence_id='approved-compression')
                raw=await agent._call_tool(ctx,'equipment.pyautogui.run',payload,state=state)
                if raw.get('ok'): virtual_utm_checkpoint(raw,'approved-compression')
                if fault=='foreign_utm': raw['specimen_id']='foreign'
                if fault=='changed_csv': Path(raw['result_file']).write_text(Path(raw['result_file']).read_text().replace('200,10.0','220,10.0'))
                if fault=='unknown_utm':
                    path=c.tools.resource('equipment_runtime')._state_path(raw['execution_id'])
                    row=json.loads(path.read_text());row['lifecycle']='EFFECT_UNKNOWN';path.write_text(json.dumps(row))
                trace['equipment_result']=raw
                loop._merge_agent_data(stage,{'equipment_result':raw})
                state.stage=Stage(loop._graph_config.next_stage(stage.value))
            else:
                name={Stage.ANALYSIS:'analysis_agent',Stage.BO:'bo_agent',Stage.GUARDIAN:'guardian_agent'}[stage]
                if stage==Stage.GUARDIAN:
                    state.stop_requested=True  # Explicit fixture limit: exactly one observed cycle.
                if stage==Stage.ANALYSIS and fault=='changed_approval':
                    state.run_metadata['runtime_approvals']['reviewed_run']['status']='denied'
                result=await c.owner._deps.agent_registry.get(name).run(state,ctx)
                if stage==Stage.ANALYSIS: trace['analysis_state']=state.model_dump(mode='json')
                trace['handlers'].append(name)
                trace['results'][stage.value]={'success':result.success,**result.data}
                loop._merge_agent_data(stage,result.data)
                if stage==Stage.GUARDIAN:
                    decision=result.data['guardian']['decision']
                    state.stage=Stage(loop._graph_config.next_stage('guardian',guardian_decision=decision))
                else: state.stage=Stage(loop._graph_config.next_stage(stage.value))
            return {'state':state}
        return execute
    monkeypatch.setattr(LangGraphRunLoop,'_make_agent_node',handler)
    monkeypatch.setattr(LangGraphRunLoop,'_emit',emit)
    return trace,ctx


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('fault',['','missing_mass','unstable_mass','foreign_mass','stale_mass','foreign_utm','unknown_utm','changed_csv','changed_approval','short_curve','invalid_unit'])
async def test_actual_analysis_guardian_bo_through_approved_run(tmp_path,monkeypatch,fault):
    from app import main
    c=prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    try:
        receive_channel(c)
        selected=frames(c,unstable=fault=='unstable_mass')
        state=c.owner._state
        state.current_experiment_spec.update(specimen_size_mm=[20.,20.,20.],geometry_type='gyroid',
            gyroid_parameterization='wall_cell_v1',cell_size_mm=7.5,wall_thickness_mm=1.,relative_density=.3,
            expected_mass_g=99., expected_print_time_min=20.)
        mass_scope={k:c.scope[k] for k in ('run_id','experiment_id','specimen_id','loop_count')}
        if fault=='foreign_mass': mass_scope['specimen_id']='foreign'
        if fault!='missing_mass': state.current_experiment_spec['cas_measurement_window']={**mass_scope,'selection':selected}
        trace,ctx=registered_cycle(c,monkeypatch,fault)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
            ready=await client.post(f'/api/equipment/profiles/{c.profile_id}/preflight',json={'measurement_scope':c.scope})
            assert ready.status_code==200,ready.text
            reseal(c);archive(c)
            review=await client.post('/api/run/start',json=request(c))
            assert review.status_code==200,review.text
            assert not trace['commands']
            aid=review.json()['approval_id']
            resolved=await client.post(f'/api/runs/fixture-run/approvals/{aid}/resolve',json={'decision':'approved','operator':'fixture'})
            assert resolved.status_code==200,resolved.text
            assert not trace['commands']
            started=await client.post('/api/run/start',json=request(c,aid))
            assert started.status_code==200,started.text
            await asyncio.wait_for(c.owner._run_task,30)
        analysis=trace['results']['analysis']['analysis']
        bo=trace['results']['bo']['bo_result']
        assert trace['handlers']==['analysis_agent','bo_agent','guardian_agent']
        expected_commands=0 if fault in ('missing_mass','unstable_mass','foreign_mass','stale_mass','invalid_unit') else 1
        assert len(trace['commands'])==expected_commands and not c.transport.sent
        assert state.run_id=='fixture-run' and state.active_session_id=='fixture-session'
        if fault:
            assert analysis['ok'] is False
            assert not bo.get('recommendation')
        else:
            assert analysis['ok'] is True,analysis
            assert analysis['utm_metrics']['specific_energy_absorption_J_per_g']==pytest.approx(.08)
            assert analysis['specimen_geometry']['mass_g']==pytest.approx(12.5)
            assert analysis['objective_evaluation']['fidelity']=='synthetic'
            assert bo['recommendation']['parameters'],bo
            assert trace['results']['guardian']['guardian']['decision']=='stop'
            persisted=c.service.store.list_evaluations(run_id=state.run_id)
            assert len(persisted)==1
            restore=OrchestratorState.model_validate(trace['analysis_state'])
            from objectives.service import ObjectiveService
            from objectives.store import ObjectiveStore
            reopened=ObjectiveService(store=ObjectiveStore(c.service.store.root,run_root=c.service.store.run_root),registry=c.service.registry)
            repeated=reopened.evaluate_received_sea(state=restore,ctx=ctx,source_meta=analysis['source'],equipment_result=trace['equipment_result'])
            assert repeated.evaluation_id==persisted[0]['evaluation_id']
            assert len(reopened.store.list_evaluations(run_id=state.run_id))==1
            assert len(trace['commands'])==1
            await fresh_process_readback(c,ctx,trace,analysis,tmp_path)
            (tmp_path/'analysis_cas_trace.json').write_text(json.dumps(trace,indent=2,default=str))
    finally: c.serial.shutdown()


async def fresh_process_readback(c,ctx,trace,analysis,tmp_path):
    import subprocess,sys
    evidence=tmp_path/'readback.json'
    evidence.write_text(json.dumps(dict(state=trace['analysis_state'], source=analysis['source'],equipment=trace['equipment_result'],
        objective_root=str(c.service.store.root),run_root=str(c.service.store.run_root),
        equipment_root=str(c.tools.resource('equipment_runtime').root))))
    # A new interpreter inside the same disconnected namespace has no serial owner.
    script='''
import json,sys
from pathlib import Path
from types import SimpleNamespace
from objectives.service import ObjectiveService
from objectives.store import ObjectiveStore
from objectives.metric_registry import MetricRegistry
from orchestrator.state import OrchestratorState
from mcp_tools.tool_registry import ToolRegistry
from utils.equipment_runtime_service import EquipmentRuntimeService
x=json.loads(Path(sys.argv[1]).read_text())
s=OrchestratorState.model_validate(x['state'])
svc=ObjectiveService(store=ObjectiveStore(Path(x['objective_root']),run_root=Path(x['run_root'])),registry=MetricRegistry.default())
tools=ToolRegistry();tools.register_resource('equipment_runtime',EquipmentRuntimeService(x['equipment_root']))
ctx=SimpleNamespace(tools=tools,paths=SimpleNamespace(run_root=Path(x['run_root'])))
try:
 result=svc.evaluate_received_sea(state=s,ctx=ctx,source_meta=x['source'],equipment_result=x['equipment'])
 assert sys.argv[2]=='accepted'
 assert abs(result.score-0.08)<1e-12 and len(svc.store.list_evaluations(run_id=s.run_id))==1
 print('reopened: once-only synthetic SEA 0.08 J/g')
except ValueError as exc:
 assert sys.argv[2]=='held',str(exc)
 print('held: '+str(exc))
'''
    before=c.tools.resource('equipment_runtime').get(c.owner._state.run_metadata['analysis_mass_receipt'])
    def reopen(expected):
        # The only process exception is this fixed read-only interpreter program,
        # still inside bwrap's network/device namespace; production Popen stays denied.
        with IsolatedPythonProcess([sys.executable,'-B','-c',script,str(evidence),expected],stdout=PIPE,stderr=PIPE,text=True) as child:
            out,err=child.communicate(timeout=20)
            return SimpleNamespace(returncode=child.returncode,stdout=out,stderr=err)
    r=reopen('accepted')
    assert r.returncode==0,r.stdout+r.stderr
    trace['fresh_process']=r.stdout.strip()
    path=c.tools.resource('equipment_runtime')._state_path(before['execution_id'])
    row=deepcopy(before);row['lifecycle']='EFFECT_UNKNOWN';path.write_text(json.dumps(row))
    r=reopen('held')
    assert r.returncode==0,r.stdout+r.stderr
    trace['unknown_receipt_restart']=r.stdout.strip()
    path.write_text(json.dumps(before))
    changed=deepcopy(before);changed['raw_result']['net_kg']=.01;path.write_text(json.dumps(changed))
    from experiments.source_mass import received_mass
    with pytest.raises(ValueError,match='incomplete, changed or foreign'):
        received_mass(OrchestratorState.model_validate(trace['analysis_state']),ctx,c.service.compiled_for_run('fixture-run'))
    path.write_text(json.dumps(before))


def test_objective_journal_once_only_and_interrupted_write(tmp_path):
    from objectives.store import ObjectiveStore, ObjectiveConflict
    from objectives.schemas import ObjectiveEvaluation
    from concurrent.futures import ThreadPoolExecutor
    store=ObjectiveStore(tmp_path/'objectives',run_root=tmp_path/'runs')
    payload=dict(evaluation_id='fixture-eval',objective_id='fixture',objective_version=1,objective_hash='a'*64,
                 observation_id='run:specimen:loop-0:analysis',score=.08,raw_value=.08,metrics={'SEA':.08},
                 provenance_refs=['synthetic'],fidelity='synthetic')
    observation=ObjectiveEvaluation(**payload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:store.record_evaluation_once(observation,run_id='run'),range(2)))
    assert results[0]==results[1] and len(store.list_evaluations(run_id='run'))==1
    with pytest.raises(ObjectiveConflict):
        store.record_evaluation_once(observation.model_copy(update={'score':.1}),run_id='run')
    # A complete global write and interrupted mirror must not create another observation.
    mirror=store.run_objective_dir('run')/'evaluations.jsonl'
    mirror.write_text('')
    store.record_evaluation_once(observation,run_id='run')
    assert len(mirror.read_text().splitlines())==1 and len(store.list_evaluations(run_id='run'))==1
    with store.evaluations_path.open('a') as f: f.write('{"interrupted":')
    before=store.evaluations_path.read_bytes()
    with pytest.raises(ValueError): store.record_evaluation_once(observation,run_id='run')
    assert store.evaluations_path.read_bytes()==before


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_selected_mass_allocation_is_bounded_by_window(tmp_path,monkeypatch):
    import tracemalloc
    from collections import deque
    c=prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    try:
        receive_channel(c);selection=frames(c)
        session=c.serial._session(c.balance_id)
        saved=deepcopy(list(session.history))
        for row in saved: row['sequence']+=1000
        for name in ('tare','gross'): selection[name]=[n+1000 for n in selection[name]]
        results={}
        for label,n in [('sparse',0),('full',1000-len(saved))]:
            with session.cv:
                session.history=deque([dict(sequence=i+1,kind='rx',received_at=time.time(),hex='00'*200) for i in range(n)]+saved,maxlen=1000)
            c.serial.mass_window(selection)
            def peak(call):
                tracemalloc.start();value=call();_,high=tracemalloc.get_traced_memory();tracemalloc.stop();return value,high
            value,selected_peak=peak(lambda:c.serial.mass_window(selection))
            _,history_peak=peak(lambda:c.serial.events(c.balance_id))
            results[label]={'selected_peak_bytes':selected_peak,'full_history_api_peak_bytes':history_peak,
                'retained_receipt_bytes':len(json.dumps(value).encode()),'retained_samples':len(value['samples'])}
            assert len(value['samples'])==6 and len(json.dumps(value))<6000
        (tmp_path/'analysis_cas_allocation.json').write_text(json.dumps(results,indent=2))
    finally:c.serial.shutdown()


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_reviewed_units_map_uses_real_bo_owner_and_standard_next_run_confirmation(tmp_path,monkeypatch):
    from app import main
    from app.inverse_route import _effective_parent
    from graphs.agent_route_preview import compile_agent_route
    from agents.core.orchestrator.capabilities import OwnerCatalog
    from agents.bo.agent import BOAgent
    from orchestrator.setup_application import SetupApplication
    c=await sea_case(tmp_path,monkeypatch)
    candidate=_effective_parent(c.draft,'orchestrator_agent')
    c.inputs['setup']={'parameter_space':{'cell_size_mm':[7.,8.],'wall_thickness_mm':[1.2]}}
    c.draft['inverse_design']['inputs_digest']=fingerprint(c.inputs)
    c.draft['authored_graph']=compile_agent_route(candidate,c.inputs)
    c.draft['digest']=fingerprint({k:v for k,v in c.draft.items() if k!='digest'})
    agent=BOAgent()
    registry=SimpleNamespace(names=lambda:['bo_agent'],active_names=lambda:['bo_agent'],get=lambda name:{'bo_agent':agent}[name])
    catalog=OwnerCatalog(registry,c.base,graph_root=Path('graphs'))
    c.owner._deps.agent_registry.get=registry.get
    c.owner._planning_setup_catalog=lambda:catalog
    c.owner._state.stage=Stage.COMPLETE;c.owner._state.loop_count=1
    before=c.owner._state.model_dump()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
        response=await client.post('/api/planning/setup/actions',json=dict(action='propose_reviewed',session_id='fixture-session',review_digest=c.draft['digest']))
        assert response.status_code==200,response.text
        row=response.json()['proposals'][0]
        proposal=c.store.proposal(row['proposal_id'])
        assert proposal['values']['bo.parameter_space']['cell_size_mm']==[7.,8.]
        assert proposal['values']['bo.parameter_space']['wall_thickness_mm']==[1.2]
        assert proposal['validation']['source']['units']['bo.parameter_space']=={'cell_size_mm':'mm','wall_thickness_mm':'mm'}
        assert c.owner._state.model_dump()==before and c.owner._run_task is None
        application=SetupApplication(c.store,catalog)
        confirmed=await application.confirm(row['proposal_id'],row['block_revision'],'confirmed-next-scope',c.owner._state)
        assert confirmed['proposal']['status']=='confirmed' and confirmed['proposal']['target']=='next_run'
        assert c.owner._state.model_dump()==before
        assert (await client.post('/api/run/start',json=request(c))).status_code==409


@pytest.mark.parametrize('value',[{'foreign':[7.,8.]},{'cell_size_mm':[True]},{'cell_size_mm':[float('nan')]},{'cell_size_mm':[1.,2.,3.]}])
def test_unit_map_rejects_untyped_or_undeclared_quantities(value):
    from app.planning_setup import _numerical_offer
    from orchestrator.experimental_setup import SetupValidationError
    from agents.bo.agent import BOAgent
    field=BOAgent().setup_descriptor()['fields'][0]
    with pytest.raises(SetupValidationError): _numerical_offer(field,value,BOAgent.DEFAULT_PARAMETER_SPACE)
