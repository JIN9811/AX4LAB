"""One isolated reviewed Run. Stage selection and agent execution belong to AX4LAB."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import shutil
import socket
import subprocess
from types import SimpleNamespace

import httpx
import pytest


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    from tools.repository_layout.sandbox import require_boundary
    require_boundary()
    original_popen = subprocess.Popen
    def deny(*args, **kwargs):
        # CPU libraries can inspect the namespace-local linker cache. No updates or shell.
        if args and args[0] == ["/sbin/ldconfig", "-p"] and not kwargs.get("shell") and not kwargs.get("executable"):
            return original_popen(*args, **kwargs)
        if args and isinstance(args[0], list) and args[0][:1] == ['fc-list']:
            raise FileNotFoundError('Font discovery unavailable')
        label = args[0][0] if args and isinstance(args[0], (list, tuple)) and args[0] else 'socket'
        raise AssertionError(f'Blocked external process or network operation: {label}')
    monkeypatch.setattr(socket.socket, 'connect', deny)
    monkeypatch.setattr(socket.socket, 'connect_ex', deny)
    monkeypatch.setattr(subprocess, 'Popen', deny)
    # A cancelled native task and its review must not leak into the next case.
    from app import main
    from dataclasses import replace
    paths = replace(main.RUNTIME_PATHS, memory_root=tmp_path/"memory", run_root=tmp_path/"runs")
    monkeypatch.setattr(main, "RUNTIME_PATHS", paths)
    graph_root = tmp_path / "graphs"
    for folder in ("modules", "configs"):
        shutil.copytree(paths.runtime_root / "graphs" / folder, graph_root / folder,
                        ignore=shutil.ignore_patterns("native_fixture.yaml", "__pycache__"))
    monkeypatch.setattr(main, "RUNTIME_GRAPH_CONFIG_ROOT", graph_root / "configs")
    monkeypatch.setattr(main, "RUNTIME_GRAPH_CONFIG_PATH", graph_root / "configs" / main.RUNTIME_GRAPH_CONFIG_PATH.name)
    monkeypatch.setattr(main, "RUNTIME_MODULE_ROOT", graph_root / "modules")
    monkeypatch.setattr(main, "RUNTIME_GRAPH_VERSION_ROOT", paths.memory_root / "graph_versions")
    from fastapi import FastAPI
    # Serial shutdown is final. Mount a fresh production router + service for this case.
    serial_app = FastAPI(openapi_url=None)
    serial_owner = main.install_serial_workspace(serial_app, paths, main.templates)
    monkeypatch.setattr(main, "existing_serial_owner", serial_owner)
    monkeypatch.setattr(main.app.router, "routes", [*serial_app.routes, *main.app.routes])
    owner = main.load_runtime(paths=paths)
    for name in ("serial.existing_owner", "serial.equipment_owner"):
        owner._deps.agent_context.tools.register_resource(name, main.existing_serial_owner)
    monkeypatch.setattr(main, "controller", owner)


async def install_review(client, tmp_path):
    from app import main
    from app.planning_dialogue import dialogue_for
    from app.inverse_route import activation_digest, evidence_bindings
    from app.route_authoring import inventory, draft_header
    from graphs.agent_route_preview import compile_agent_route
    from graphs.version_store import GraphVersionStore
    from objectives.schemas import ObjectiveSpec
    from orchestrator.setup_application import SetupApplication
    from orchestrator.approval_binding import fingerprint
    from orchestrator.state import Mode, OrchestratorState
    from tests.unit.test_virtual_device_llm_execution import virtualize
    from tests.unit.test_serial_service import FakeTransport
    from utils.equipment_profiles import build_execution_contract
    from virtual_cycle_fixture import cycle_route, archive, SEA_PROTOCOL, sea
    c = main.controller
    state = c._state
    state.mode = Mode.TEST
    state.active_goal = 'Measure loading SEA at half height on the reviewed specimen'
    state.current_experiment_spec['specimen_id'] = 'fixture-specimen'
    virtualize(state, tmp_path)
    store = c._setup_store()
    d = dialogue_for(c)
    base, candidate, _ = cycle_route()
    # BO declares Design as its preparation owner. Install its real stage binding in this replay.
    from graphs.schema import GraphEdge
    from graphs.agent_edits import AddNode, Connect
    installed = c._active_graph_config()
    design = next(n for n in installed.nodes if n.stage == 'design')
    base.nodes.append(design)
    base.stage_dispatch['design'] = design.id
    base.edges += [GraphEdge(source='dispatch',target=design.id,condition='design'),GraphEdge(source=design.id,target='step_complete')]
    actions = candidate.graph_edit.actions
    actions.insert(0, AddNode(op='add_node',stage='design',purpose='Review next geometry'))
    for edge in actions:
        if isinstance(edge, Connect) and edge.source=='guardian' and edge.when=='guardian_decision:continue':
            edge.target='design'
    actions.append(Connect(op='connect',source='design',target='equipment',reason='Evaluate the reviewed next geometry',default_route=True))
    # Never publish a synthetic review as an installed graph in another run.
    graph = main.RUNTIME_GRAPH_CONFIG_ROOT / 'native_fixture.yaml'
    GraphVersionStore(graph,tmp_path/'versions').write_active(base.model_dump(mode='json'))
    c._active_graph_config_path = graph
    owners = c._planning_setup_catalog()
    setup = SetupApplication(store, owners)
    selected = {'cell_size_mm': 7}
    for key,value in selected.items():
        block = store.ensure_block('conversation.input.'+key, c._deps.orchestrator_agent_name, {key:None})
        store.propose(block['block_id'],block['block_revision'],{key:value},'synthetic-operator-turn')
    domain = owners.readback('bo_agent',state)['parameter_space']
    domain['cell_size_mm'] = [7.0]
    normalized = owners.validate('bo_agent',{'parameter_space':domain}, state)['values']['parameter_space']
    assert normalized['cell_size_mm'] == [7.0]
    block = store.ensure_block('bo.parameter_space','bo_agent',{})
    prop = store.propose(block['block_id'],block['block_revision'],{'bo.parameter_space':normalized},'fixture-owner-proposal')
    await setup.confirm(prop['proposal_id'],prop['block_revision'],'fixture-setup-approval',
                        OrchestratorState(run_id='prior-planning-run',experiment_id=state.experiment_id))
    applied = await setup.activate_for_new_run(state)
    assert applied['admission']['status'] == 'admitted', applied['admission']
    assert d.values() == selected
    svc = c._deps.agent_context.tools.resource('objective.service')
    obj = svc.create_draft(ObjectiveSpec(objective_id='native-sea', version=1, name='Loading SEA',
        intent=state.active_goal, direction='maximize', expression={'op':'metric','metric_id':sea.METRIC},
        metadata={'experimental_protocols':{sea.METRIC:sea.METHOD},'sea_protocol':SEA_PROTOCOL}))
    svc.validate(obj.objective_id,1)
    svc.preview(obj.objective_id,1,[dict(observation_id='preview',metrics={sea.METRIC:.08},
        fidelity='synthetic',provenance_refs=['fixture-preview'])])
    svc.approve(obj.objective_id,1,operator='fixture-operator')
    svc.activate(obj.objective_id,1,run_id=state.run_id,operator='fixture-operator')
    archive(SimpleNamespace(owner=c,root=Path(c._logger_bundle.run_dir),service=svc))
    # Provision inert fixture settings through the actual profile and shared serial owner.
    profile_registry = main._equipment_profile_registry()
    profile = profile_registry.get(profile_registry.selected_id)
    bridge = main._equipment_bridge_for_profile(profile.profile_id)
    bridge.save_connection(dict(candidate_alias='offline',host='192.0.2.42',port=8765,token='offline-fixture',select=True))
    contract = build_execution_contract(profile,runtime_mode='test')
    bridge.save_utm_profile({**contract.bridge_payload,'program_id':contract.program_id,'export_glob':'*.csv',
        'require_screen_assertions':True,'locators':{key:{'image_path':key+'.png'} for key in profile.required_locators}})
    result = await client.get('/api/serial/profiles')
    assert result.status_code == 200
    serial = main.existing_serial_owner()
    transport = FakeTransport(reply=False)
    serial.port_provider = lambda: [dict(port='/dev/mock-scale',device_id='test-scale',available=True)]
    serial.transport_factory = lambda settings: transport
    p = serial.create_profile({'module_id':'cas_mwii_plus','settings':{'port':'/dev/mock-scale','stale_after_s':60}})
    serial.connect(p['id'])
    transport.queue.put(b'13:00:00 W: 12.50 g\n')
    for i in range(100):
        if serial.latest(p['id'])['measurement']: break
        await asyncio.sleep(.005)
    sel = dict(run_id=state.run_id,experiment_id=state.experiment_id,specimen_id='fixture-specimen',
        loop_count=0,objective_hash=svc.compiled_for_run(state.run_id).objective_hash,balance_profile_id=p['id'])
    async def review_ready_channel():
        result = await client.post(f'/api/equipment/profiles/{profile.profile_id}/preflight', json={'measurement_scope':sel})
        assert result.status_code == 200, result.text
        _,env,names=inventory(c,include_studies=False)
        assert not env['objective']['holds'], env['objective']
        candidate.protocol.endpoints[0].metric=sea.METRIC
        candidate.protocol.endpoints[0].unit='J/g'
        candidate.protocol.endpoints[0].method=sea.METHOD
        # Recorded proposal data only. Use the actual scope encoder and installed handler/module catalog.
        from app.inverse_route import _author_inputs
        msg='Measure loading SEA at half the height using this specimen'
        inputs,evidence=_author_inputs(c,env,d.values(),msg)
        inputs['evidence_bindings']=evidence_bindings(inputs['capabilities'])
        assert inputs['setup'] == selected, inputs['setup']
        program = candidate.graph_edit.model_dump(exclude_none=True)
        draft = draft_header(candidate,env,names,None,'new_route_draft','offline-recorded')
        draft.update(run_id=state.run_id,session_id=c._planning_session_id,setup_revision=store.revision(),
            authored_graph=compile_agent_route(candidate,inputs),knowledge_evidence={'cited_source_ids':[]},
            planning_brief={'initial_request':msg},inverse_design=dict(input_contract_version=5,
            activation_digest=activation_digest(c,names),
            operator_request=msg,author_agent=c._deps.orchestrator_agent_name,program=program,program_digest=fingerprint(program),
            proposed_itinerary=[s.model_dump(exclude_none=True) for s in candidate.steps],
            proposed_protocol=candidate.protocol.model_dump(exclude_none=True),
            response_digest=fingerprint(candidate.model_dump(exclude_none=True)),inputs_digest=fingerprint(inputs)))
        draft['digest']=fingerprint(draft)
        d.pending=dict(kind='conversation',purpose='route_design',request={'draft':draft})
        return draft
    return c, await review_ready_channel(), transport, serial, p, review_ready_channel


@pytest.mark.asyncio
async def test_actual_approved_dispatch_stops_without_attributed_mass(isolated,tmp_path,monkeypatch):
    from app import main
    from orchestrator.approval_binding import fingerprint
    c=main.controller
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://127.0.0.1') as client:
            c,draft,transport,serial,p,refresh_review=await install_review(client,tmp_path)
            state=c._state
            ids=(state.run_id,state.experiment_id,state.active_session_id)
            body=dict(mode='test',reviewed_plan={'session_id':ids[2],'review_digest':draft['digest']})
            readback = state.run_metadata['bo_settings']['parameter_space']
            old = deepcopy(readback['cell_size_mm'])
            readback['cell_size_mm'] = [8.]
            mismatch = await client.post('/api/run/start', json=body)
            assert mismatch.status_code == 409 and c._run_task is None, mismatch.text
            readback['cell_size_mm'] = old
            review=await client.post('/api/run/start',json=body)
            assert review.status_code==200,review.text
            contract=review.json()['contract']
            assert contract['setup']['values']=={'cell_size_mm':7.0}
            assert contract['measurement_requirements_digest']
            aid=review.json()['approval_id']
            assert review.json()['status']=='awaiting_approval' and c._run_task is None
            body['reviewed_plan']['approval_id']=aid
            assert (await client.post('/api/run/start',json=body)).status_code==409
            assert c._run_task is None
            resolve=f'/api/runs/{ids[0]}/approvals/{aid}/resolve'
            sequence = serial.latest(p['id'])['measurement']['sequence']
            transport.queue.put(b'13:00:01 W: 12.50 g\n')
            for i in range(100):
                if sequence != serial.latest(p['id'])['measurement']['sequence']:
                    break
                await asyncio.sleep(.005)
            assert sequence != serial.latest(p['id'])['measurement']['sequence']
            stale = await client.post(resolve, json={'decision':'approved','operator':'fixture-operator'})
            assert stale.status_code == 409 and c._run_task is None, stale.text
            draft = await refresh_review()
            body['reviewed_plan'] = {'session_id':ids[2], 'review_digest':draft['digest']}
            fresh = await client.post('/api/run/start',json=body)
            assert fresh.status_code == 200, fresh.text
            old_aid, aid = aid, fresh.json()['approval_id']
            assert old_aid != aid
            body['reviewed_plan']['approval_id'] = old_aid
            assert (await client.post('/api/run/start',json=body)).status_code == 409
            assert c._run_task is None
            body['reviewed_plan']['approval_id'] = aid
            resolve=f'/api/runs/{ids[0]}/approvals/{aid}/resolve'
            contract=fresh.json()['contract']
            # Exercise the unavailable-provider path deterministically, without relying
            # on the environment's fallback client or interpreting a non-JSON reply.
            from agents.base_agent import AgentContext
            async def unavailable(self, task_type, *args, **kwargs):
                raise RuntimeError(f"{task_type} unavailable in the disconnected lab")
            monkeypatch.setattr(AgentContext, "complete", unavailable)
            accepted=await client.post(resolve,json={'decision':'approved','operator':'fixture-operator'})
            assert accepted.status_code==200,accepted.text
            start=await client.post('/api/run/start',json=body)
            assert start.status_code==200,start.text
            assert start.json()['contract_digest']==fingerprint(contract)
            task=c._run_task
            assert task is not None
            for i in range(120):
                if (state.run_metadata.get('equipment_agent_payload') or state.run_metadata.get('orchestrator_waiting_entry') or state.is_paused or task.done()): break
                await asyncio.sleep(.1)
            gates=state.run_metadata.get('guardian_gates',[])
            checkpoint = state.run_metadata['orchestrator_waiting_entry']
            handoff = state.run_metadata['orchestrator_checkpoints'][checkpoint]
            assert state.stage.value == 'equipment' and checkpoint.startswith('entry:')
            assert handoff['status'] == 'deferred'
            assert handoff['payload']['authorization_request']['candidate'] == 'equipment'
            assert handoff['payload']['authorization_scope']['run_id'] == ids[0]
            assert handoff['payload']['decision']['status'] == 'failed'
            assert 'orchestrator_plan' in handoff['wait']['condition']
            assert not state.run_metadata.get('equipment_agent_payload')
            assert not state.experiment_evaluations and not state.run_metadata.get('analysis_mass_receipt')
            # Check the independent mass admission on the very same approved state.
            from experiments.source_mass import scope
            ctx = c._deps.agent_context
            compiled = ctx.tools.resource('objective.service').compiled_for_run(ids[0])
            with pytest.raises(ValueError, match='exact Run and specimen'):
                scope(state, ctx, compiled)
            assert ids==(state.run_id,state.experiment_id,state.active_session_id)
            assert not transport.sent
            tools=state.run_metadata.get('tool_call_records',[])
            assert not [r for r in tools if r.get('tool')=='equipment.pyautogui.run' and r.get('status')=='completed' and r.get('result_ok') is True], tools
            assert (await client.post('/api/run/start',json=body)).status_code==409
            (tmp_path / 'reviewed_cycle.json').write_text(json.dumps(dict(run_id=ids[0],session_id=ids[2],
                review_digest=draft['digest'],contract_digest=fingerprint(contract),approval_id=aid,setup=contract['setup']['values'],
                started=start.json(),rejections={'owner_mismatch':mismatch.status_code,'stale_readiness':stale.status_code},
                handoff={'status':handoff['status'],'checkpoint':checkpoint,'condition':handoff['wait'].get('condition')},cas_attribution='no approved acquisition window',stage=state.stage.value,post_gates=[(g['stage'],g['phase'],g['reason_code']) for g in gates],
                equipment_summary=state.run_metadata.get('equipment_report'),equipment_result=state.run_metadata.get('equipment_result'),
                tool_results=[(t['tool'],t['status'],t['result_ok']) for t in tools],evaluations=len(state.experiment_evaluations),
                cas_tx=len(transport.sent)),default=str,indent=2))
    finally:
        if c._run_task and not c._run_task.done():
            c._run_task.cancel()
            await asyncio.gather(c._run_task,return_exceptions=True)
        if main.existing_serial_owner(): main.existing_serial_owner().shutdown()


def test_synthetic_sea_changes_real_acquisition(isolated, monkeypatch, tmp_path):
    import ctypes.util
    from importlib.metadata import version
    from learning.bo_parameter_space import BOParameterSpace
    from learning.botorch_backend import propose_next
    from utils.compute_pool import compute_enabled

    assert not compute_enabled()
    # Torch and threadpoolctl probe libdl/libc even for CPU acquisition. Use
    # installed Linux libraries without ctypes spawning a compiler.
    find_library = ctypes.util.find_library
    sonames = {"dl": "libdl.so.2", "c": "libc.so.6"}
    monkeypatch.setattr(ctypes.util, "find_library",
                        lambda name: sonames.get(name) or find_library(name))
    space = BOParameterSpace.from_mapping({'cell_size_mm': [6., 9.]})
    locations = [6., 7., 8., 9.]
    runs = []
    for scores in ([.04, .10, .07, .02], [.02, .07, .10, .04]):
        observed = [{'parameters': {'cell_size_mm': x}, 'score': y} for x, y in zip(locations, scores)]
        proposal = propose_next(parameter_space=space, observations=observed, random_seed=7,
            num_restarts=2, raw_samples=16, fit_max_iter=15)
        assert proposal.backend_active == 'botorch'
        cell = proposal.candidate['cell_size_mm']
        assert 6 < cell < 9 and all(abs(x-cell)>1e-6 for x in locations)
        runs.append({'synthetic_sea_j_per_g': scores, 'next_cell_mm': cell,
                     'surrogate': proposal.model, 'acquisition': proposal.acquisition})
    assert runs[0]['next_cell_mm'] < 7.5 < runs[1]['next_cell_mm']
    (tmp_path / 'adaptive.json').write_text(json.dumps({'scope':'independent numerical backend fixture',
        'metric':'specific_energy_absorption_j_per_g','locations_mm':locations,
        'botorch_version':version('botorch'),'random_seed':7,'runs':runs}, indent=2))

@pytest.mark.parametrize(('key', 'value', 'domain', 'matches'), [
    ('cell_size_mm', 7, [7.0], True),
    ('cell_size_mm', 7, [7.0, 8.0], False),
    ('cell_size_bounds_mm', [7, 8], [7.0, 8.0], True),
    ('cell_size_bounds_mm', [7, 9], [7.0, 8.0], False),
])
def test_fixed_parameter_and_approved_range_have_distinct_meanings(key, value, domain, matches):
    from app.reviewed_run import _matches_owner_value
    assert _matches_owner_value(key, value, {}, {'cell_size_mm': domain}) is matches


def test_invalid_geometry_cannot_be_admitted_as_a_fixed_value():
    from app.reviewed_run import _matches_owner_value
    for invalid in (True, [7, 8], '7 mm'):
        with pytest.raises(ValueError):
            _matches_owner_value('cell_size_mm', invalid, {}, {'cell_size_mm':[7.]})
