"""Inert stage adapters compose production contracts; no optional lab runtime is installed."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import asyncio
import hashlib
import json
import struct
import time

from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode, OrchestratorState, Stage
from experiments.disconnected_lab import sea
from test_runtime_binding import fixture
from test_approved_run_binding import RecordedSetupOwner

SEA_PROTOCOL = dict(method=sea.METHOD, axis='z', strain_interval=[0, 0.5], geometry_reference=sea.REFERENCE)


def cycle_route():
    from graphs.schema import GraphNode, GraphEdge
    from graphs.agent_edits import GraphEditProgram
    from agents.core.orchestrator.experiment_route import Step
    base, candidate, inputs = fixture()
    for stage, owner in [('equipment', 'equipment_agent'), ('bo', 'bo_agent')]:
        base.nodes.append(GraphNode(id=stage, label=stage, stage=stage, kind='agent', handler='agent.'+owner, module_id='modules/'+stage))
        base.stage_dispatch[stage] = stage
        base.edges += [GraphEdge(source='dispatch', target=stage, condition=stage), GraphEdge(source=stage, target='step_complete')]
        inputs['capabilities'][stage] = {'operations': [], 'predicates': []}
    rows = [('idle','equipment',None,True),('equipment','analysis',None,True),('analysis','bo',None,True),
            ('bo','guardian',None,True),('guardian','complete','guardian_decision:stop',False),
            ('guardian','equipment','guardian_decision:continue',False),('guardian','error','guardian_decision:error',True)]
    actions = [dict(op='add_node', stage=s, purpose='Explicit disconnected acceptance fixture') for s in ('equipment','analysis','bo')]
    actions += [dict(op='connect', source=a, target=b, when=w, default_route=d, reason='Approved acceptance fixture') for a,b,w,d in rows]
    candidate.graph_edit = GraphEditProgram(title='Recorded compression and SEA acceptance fixture', actions=actions)
    candidate.steps = [Step(stage=s, purpose='Fixture step') for s in ('idle','equipment','analysis','bo','guardian','complete')]
    return base, candidate, inputs


async def sea_case(tmp_path, monkeypatch):
    from app import main, inverse_route, route_authoring, planning_dialogue
    from app.controller import MainController
    from graphs.agent_route_preview import compile_agent_route
    from objectives.service import ObjectiveService
    from objectives.store import ObjectiveStore
    from objectives.metric_registry import MetricRegistry
    from objectives.schemas import ObjectiveSpec
    from orchestrator.experimental_setup import SetupStore
    from orchestrator.setup_application import SetupApplication
    from graphs.version_store import GraphVersionStore

    base, candidate, inputs = cycle_route()
    candidate.protocol.endpoints[0].metric = sea.METRIC
    candidate.protocol.endpoints[0].method = sea.METHOD
    candidate.protocol.endpoints[0].unit = 'J/g'
    inputs['setup'] = {'gauge_length_mm': 20.0}
    inputs['objective'] = {'metrics': [{'metric': sea.METRIC, 'unit': 'J/g', 'method': sea.METHOD}]}
    state = OrchestratorState(run_id='fixture-run', experiment_id='fixture-specimen',
                             active_session_id='fixture-session', mode=Mode.TEST,
                             active_goal='Maximize loading SEA over the approved zero to 50 percent strain window',
                             current_experiment_spec={'specimen_id': 'fixture-specimen'})
    (tmp_path / 'setup').mkdir()
    store = SetupStore(tmp_path / 'setup', 'fixture-session')
    owners = RecordedSetupOwner()
    setup = SetupApplication(store, owners)
    block = store.ensure_block('dimensions', ['analysis_agent'], {})
    p = store.propose(block['block_id'], block['block_revision'], {'fixture.gauge': 20.0}, 'proposal')
    await setup.confirm(p['proposal_id'], p['block_revision'], 'confirm',
                        OrchestratorState(run_id='prior-planning-run', experiment_id='fixture-specimen'))
    await setup.activate_for_new_run(state)
    service = ObjectiveService(store=ObjectiveStore(tmp_path / 'objectives', run_root=tmp_path / 'runs'),
                               registry=MetricRegistry.default())
    spec = service.create_draft(ObjectiveSpec(objective_id='fixture-objective', version=1,
          name='Coupon compression', intent=state.active_goal, direction='maximize',
          expression={'op': 'metric', 'metric_id': sea.METRIC},
          metadata={'experimental_protocols': {sea.METRIC: sea.METHOD}, 'sea_protocol': SEA_PROTOCOL}))
    service.validate(spec.objective_id, 1)
    service.preview(spec.objective_id, 1, [{'observation_id': 'synthetic-preview',
        'metrics': {sea.METRIC: 200.0}, 'fidelity': 'synthetic', 'provenance_refs': ['fixture']}])
    service.approve(spec.objective_id, 1, operator='fixture-operator')
    service.activate(spec.objective_id, 1, run_id=state.run_id, operator='fixture-operator')
    env = {'synthetic_inventory': True, 'objective': {'objective_hash': service.compiled_for_run(state.run_id).objective_hash, 'holds': [], 'sha256': fingerprint('recorded-readiness')}}
    record = {'input_contract_version': 5, 'author_agent': 'orchestrator_agent',
        'program': candidate.graph_edit.model_dump(exclude_none=True),
        'program_digest': fingerprint(candidate.graph_edit.model_dump(exclude_none=True)),
        'proposed_itinerary': [s.model_dump(exclude_none=True) for s in candidate.steps],
        'proposed_protocol': candidate.protocol.model_dump(exclude_none=True),
        'response_digest': fingerprint(candidate.model_dump(exclude_none=True)),
        'inputs_digest': fingerprint({**inputs, 'evidence_bindings': {}})}
    inputs['evidence_bindings'] = {}
    draft = dict(kind='plan', language=candidate.language, summary=candidate.summary, model='recorded-fixture',
        run_id=state.run_id, session_id=state.active_session_id, revision=1, setup_revision=store.revision(),
        environment=fingerprint(env), authored_graph=compile_agent_route(candidate, inputs), inverse_design=record)
    draft['digest'] = fingerprint(draft)
    pending = {'purpose': 'route_design', 'request': {'draft': draft}}
    root = tmp_path / 'runs' / state.run_id; root.mkdir(parents=True, exist_ok=True)
    base_path = tmp_path / 'base.yaml'
    GraphVersionStore(base_path, tmp_path / 'versions').write_active(base.model_dump(mode='json'))
    owner = object.__new__(MainController)
    owner._state = state; owner._planning_session_id = state.active_session_id; owner._run_task = None
    owner._planning_handoff_active = lambda: False
    owner._planning_pending_request = lambda: pending
    owner._active_graph_config_path = base_path
    owner._active_graph_module_root = lambda: Path.cwd() / "graphs"
    owner._setup_store = lambda: store
    owner._planning_setup_catalog = lambda: owners
    owner._active_safety_sources = lambda: {}
    owner._paths = SimpleNamespace(runtime_root=Path.cwd(), run_root=tmp_path / 'runs')
    owner._logger_bundle = SimpleNamespace(run_dir=root)
    owner._deps = SimpleNamespace(orchestrator_agent_name='orchestrator_agent',
        system_config={'loop_interval_seconds': 0},
        agent_context=SimpleNamespace(tools=SimpleNamespace(resource=lambda name: service)),
        agent_registry=SimpleNamespace(names=lambda: ['equipment_agent', 'analysis_agent', 'guardian_agent', 'bo_agent', 'orchestrator_agent'],
                                      active_names=lambda: ['equipment_agent', 'analysis_agent', 'guardian_agent', 'bo_agent', 'orchestrator_agent']))
    owner._qualifying_terminal_error_from_trace = lambda: None
    owner._trace = SimpleNamespace(snapshot=lambda: [])
    owner._schedule_post_run_vllm_transition = lambda: None
    events = []
    async def broadcast(event): events.append(event)
    async def emit(**kw): events.append(kw); return kw
    owner._broadcast_event = broadcast; owner.emit_runtime_event = emit
    monkeypatch.setattr(main, 'controller', owner)
    monkeypatch.setattr(route_authoring, 'inventory', lambda *a, **kw: ({base.id: base}, env, []))
    # Recorded owner inventory is the fixture boundary; scope hashing and restoration are real.
    monkeypatch.setattr(inverse_route, '_inputs', lambda *a, **kw: deepcopy(inputs))
    monkeypatch.setattr(planning_dialogue, 'dialogue_for', lambda c: SimpleNamespace(values=lambda: inputs['setup']))
    return SimpleNamespace(owner=owner, draft=draft, inputs=inputs, store=store, service=service,
                           base=base, root=root, events=events, pending=pending, candidate=candidate, env=env)


def prepare_devices(case, tmp_path, monkeypatch):
    from app import main, route_authoring
    from app.scientific_preflight import balance_snapshot
    from app.scientific_review import measurement_plan
    from device_bridges.serial_communication.service import SerialService
    from tests.unit.test_serial_service import FakeTransport
    from tests.unit.test_equipment_agent import _tools
    from tests.unit.test_virtual_device_llm_execution import virtualize
    from utils.equipment_profiles import EquipmentProfileRegistry, build_execution_contract
    from agents.equipment.agent import LabEquipmentAgent
    from agents.analysis.agent import AnalysisAgent
    from agents.bo.agent import BOAgent
    from agents.core.guardian.agent import GuardianAgent

    owner, state = case.owner, case.owner._state
    tools = _tools(tmp_path)
    tools.register_resource('objective.service', case.service)
    owner._deps.agent_context.tools = tools
    owner._deps.paths = SimpleNamespace(memory_root=tmp_path / 'memory')
    registry = EquipmentProfileRegistry.default(memory_root=owner._deps.paths.memory_root)
    selected = registry.get(registry.selected_id)
    contract = build_execution_contract(selected, runtime_mode='test')
    state.current_experiment_spec['equipment_profile_id'] = selected.profile_id
    virtualize(state, tmp_path)
    agents = {'equipment_agent': LabEquipmentAgent(), 'analysis_agent': AnalysisAgent(), 'bo_agent': BOAgent(), 'guardian_agent': GuardianAgent()}
    owner._deps.agent_registry.get = lambda name: agents[name]
    bridge = tools.resource('equipment.bridge')
    bridge.save_connection({'candidate_alias':'fixture','host':'192.0.2.42','port':8765,'token':'synthetic-test','select':True})
    bridge.save_utm_profile({'program_id':contract.program_id,'export_glob':'*.csv','require_screen_assertions':True,
        **contract.bridge_payload,'locators':{key:{'image_path':key+'.png'} for key in selected.required_locators}})
    def forbidden(*args, **kwargs):
        raise AssertionError('No physical equipment or worker transport may be reached')
    monkeypatch.setattr(bridge, '_live_post', forbidden)
    monkeypatch.setattr(bridge, '_live_precheck', forbidden)
    monkeypatch.setattr(main, '_equipment_profile_registry', lambda: registry)
    monkeypatch.setattr(main, '_equipment_bridge_for_profile', lambda profile_id: bridge if profile_id == selected.profile_id else None)
    monkeypatch.setattr(main, '_equipment_profile_metadata', lambda *a: {})
    monkeypatch.setattr(main, '_equipment_profile_workspace_settings', lambda *a: {})
    transport = FakeTransport(reply=False)
    serial = SerialService(tmp_path/'serial.json', tmp_path/'serial-logs',
        port_provider=lambda:[{'port':'/dev/fake1','device_id':'synthetic-scale','available':True}],
        transport_factory=lambda settings: transport)
    p = serial.create_profile({'name':'Synthetic CAS owner','module_id':'cas_mwii_plus',
        'settings':{'port':'/dev/fake1','stale_after_s':60}})
    monkeypatch.setattr(main, 'existing_serial_owner', lambda: serial)
    tools.register_resource('serial.existing_owner', lambda: serial)
    case.tools, case.bridge, case.serial, case.transport, case.balance_id = tools, bridge, serial, transport, p['id']
    case.profile_id = selected.profile_id
    case.profile_contract = contract.to_safe_dict()
    case.scope = {'run_id':state.run_id,'experiment_id':state.experiment_id,'specimen_id':state.current_experiment_spec['specimen_id'],
                  'loop_count':state.loop_count,'objective_hash':case.service.compiled_for_run(state.run_id).objective_hash,
                  'balance_profile_id':p['id']}
    def environment(*args, **kwargs):
        plan = measurement_plan(owner, case.base, {})
        public = {key: plan[key] for key in ('objective_hash', 'metrics', 'holds', 'sha256')}
        public['required_stages'] = sorted({row['node_id'] for row in plan['owners'].values()})
        context = {'objective': public}
        if kwargs.get('include_measurement_plan'):
            context['execution_measurement_plan'] = plan
        return {case.base.id:case.base}, context, []
    monkeypatch.setattr(route_authoring, 'inventory', environment)
    case.environment = environment
    case.measurement_plan = lambda: measurement_plan(owner, case.base, {})
    return case


def receive_channel(case):
    case.serial.connect(case.balance_id)
    case.transport.queue.put(b'12:00:00 W: 12.5 g\n')
    deadline = time.monotonic() + 1
    while case.serial.latest(case.balance_id)['measurement'] is None:
        if time.monotonic() > deadline:
            raise AssertionError('Synthetic frame not received')
        time.sleep(.005)


def reseal(case):
    case.draft['environment'] = fingerprint(case.environment()[1])
    case.draft['digest'] = fingerprint({k:v for k,v in case.draft.items() if k != 'digest'})


def archive(case):
    from experiments.disconnected_lab.provenance import planning_design
    from workspaces.design.engine import request_sha256
    state = case.owner._state
    plan = dict(run_id=state.run_id, experiment_id=state.experiment_id, specimen_id='fixture-specimen', cycle=0)
    directory = case.root/'planning'/'fixture-specimen'; directory.mkdir(parents=True)
    # A tiny labelled geometry fixture, not a generated or physically validated design.
    mesh = b'fixture'.ljust(80,b'\0') + struct.pack('<I',1) + struct.pack('<12fH',0,0,0,0,0,0,10,0,0,0,10,20,0)
    (directory/'specimen.stl').write_bytes(mesh)
    profile = dict(design_profile_id='synthetic-coupon',design_profile_revision=1)
    request = {'fixture':'20mm-coupon'}
    specification = {**profile, 'specimen_id':'fixture-specimen','candidate_id':'synthetic-candidate','geometry_request':request,
        'geometry_receipt':dict(schema='ax4lab.geometry_receipt.v1',quality='final',ok=True,final_geometry_valid=True,
            identity={**profile,**{k:plan[k] for k in ('run_id','experiment_id','specimen_id')},'candidate_id':'synthetic-candidate'},
            request=request,request_sha256=request_sha256(request),bounds_mm=[[0,0,0],[10,10,20]],
            artifacts={'stl':{'sha256':hashlib.sha256(mesh).hexdigest(),'size_bytes':len(mesh)}})}
    (directory/'experiment_spec.json').write_text(json.dumps(specification))
    plan['design'] = planning_design(case.root, plan)
    plan['sea'] = sea.reviewed_context(case.root, plan, case.service.compiled_for_run(state.run_id), check_mesh=True)
    case.plan = plan
    return plan


def recording_cycle(case, monkeypatch, mass, *, short_curve=False):
    """Only stage orchestration is fixture glue; tool, parser, provenance and BO admission are real."""
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    from graphs.schema import load_module_config
    from device_bridges.windows_pyautogui.dispatch import send_once
    from experiments.disconnected_lab import provenance
    from experiments.disconnected_lab.contracts import digest
    from agents.equipment.agent import LabEquipmentAgent
    from agents.bo.agent import BOAgent

    owner, state = case.owner, case.owner._state
    owner._logger_bundle.logger = SimpleNamespace(_jsonl_path=case.root/'events.jsonl')
    owner._execution_orchestrator_settings = {}
    owner._execution_module_configs = {name:load_module_config(Path('graphs/modules')/name/'module.yaml').model_dump(mode='json')
                                      for name in ('equipment','analysis','bo','guardian')}
    owner._run_owner_catalog = lambda: SimpleNamespace(describe=lambda *a: [])
    async def publication(loop): return False
    owner._resume_design_publication = publication
    trace = {'boundary':'local virtual_bridge simulator; HTTP transport forbidden','commands':[],'events':[], 'hold':None}
    case.trace = trace
    def export(run_id,specimen_id,height,strain):
        assert (run_id,specimen_id,height,strain) == ('fixture-run','fixture-specimen',20,.5)
        path = case.root/'raw.csv'
        upper = 9 if short_curve else 10
        path.write_bytes(f'Time,Load,Disp,Table\r\nsec,N,mm,mm\r\n0,0,0,0\r\n1,200,{upper},{upper}\r\n'.encode())
        return path
    case.bridge._simulated_utm_export = export
    original = case.bridge._run_simulator
    def capture(payload):
        command = {k:v for k,v in payload.items() if not callable(v)}
        # Reuse the canonical durable dispatch claim at the inert boundary.
        def send():
            trace['commands'].append(json.loads(json.dumps(command)))
            return original(payload)
        return send_once(case.tools.resource('equipment_runtime'),'virtual',case.profile_id,'local-simulator',command,send)
    monkeypatch.setattr(case.bridge, '_run_simulator', capture)
    async def emit(self, **event):
        case.events.append(event)
    def handler(self, stage):
        async def execute(runtime_state):
            state = runtime_state['state']
            assert state.run_metadata['runtime_approvals']['reviewed_run']['status'] == 'approved'
            try:
                if stage == Stage.EQUIPMENT:
                    data = provenance.verify_mass_fixture(mass, state.run_id, 'fixture-specimen', state.loop_count)
                    kg = provenance.specimen_mass_kg(data,state.run_id,'fixture-specimen',state.loop_count)
                    case.mass = dict(kg=kg,source=data['source'],receipt=digest(data))
                    agent = LabEquipmentAgent()
                    payload = agent._base_run_payload(state)
                    payload.update(agent._raw_csv_export_context(state, payload['source_stage_context']))
                    payload.update(program_id='utm_compression_start_v1', sequence_id='approved-compression')
                    result = await agent._call_tool(SimpleNamespace(tools=case.tools, paths=SimpleNamespace(run_root=owner._paths.run_root, memory_root=owner._deps.paths.memory_root)), 'equipment.pyautogui.run', payload, state=state)
                    provenance.virtual_utm_checkpoint(result,'approved-compression')
                    case.raw = result
                    trace['profile_id'] = case.profile_id
                    trace['completion'] = {k:result[k] for k in ('mode','status','actuation_performed','execution_id')}
                elif stage == Stage.ANALYSIS:
                    plan = case.plan
                    ref = Path(case.raw['result_file']).relative_to(case.root).as_posix()
                    evidence = {k:plan[k] for k in ('run_id','specimen_id','design')}
                    evidence.update(route_digest=digest(plan),mass=case.mass,utm={
                        'mass_receipt':case.mass['receipt'],'sea_context_sha256':digest(plan['sea']),
                        'raw_file':ref,'raw_sha256':hashlib.sha256((case.root/ref).read_bytes()).hexdigest(),
                        'test_id':'synthetic-utm','source':'synthetic_qmesys_csv','receipt':case.raw['execution_id']})
                    observation = sea.observation(case.root,plan,evidence,'utm',case.service.compiled_for_run(state.run_id))
                    case.observation = observation
                    trace['observation'] = observation
                    state.latest_analysis = {'bo_handoff':{'status':'blocked','reason':'Synthetic source is not a production BO observation'}}
                elif stage == Stage.BO:
                    result = await BOAgent()._run_task(state,SimpleNamespace(tools=case.tools,paths=owner._paths),{})
                    assert not result.success
                    trace['hold'] = result.data['bo_result']['failure_code']
                if stage == Stage.GUARDIAN:
                    state.stage = Stage(self._graph_config.next_stage('guardian',guardian_decision='stop'))
                else:
                    state.stage = Stage(self._graph_config.next_stage(stage.value))
            except (ValueError, KeyError) as exc:
                trace['hold'] = str(exc)
                state.stage = Stage.ERROR
            trace['events'].append({'stage':stage.value,'next':state.stage.value})
            return {'state':state}
        return execute
    monkeypatch.setattr(LangGraphRunLoop,'_make_agent_node',handler)
    monkeypatch.setattr(LangGraphRunLoop,'_emit',emit)
    return trace
