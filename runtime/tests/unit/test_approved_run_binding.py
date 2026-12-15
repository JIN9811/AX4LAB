"""Recording-only admission at the existing Run and approval APIs."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import asyncio
import json

import httpx
import pytest

from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode, OrchestratorState, Stage
from test_runtime_binding import fixture


class RecordedSetupOwner:
    def describe(self, state, ctx):
        return [dict(owner='analysis_agent', node_id='analysis', handler='agent.analysis_agent',
                     contract_version='fixture.v1', setup={'write_enabled': True,
                     'fields': [{'id': 'fixture.gauge', 'field': 'gauge_length_mm'}]})]

    def validate(self, owner, values, state):
        assert owner == 'analysis_agent' and values['gauge_length_mm'] > 0
        return {'values': values}

    async def apply(self, owner, values, state, request_id):
        state.current_experiment_spec.update(values)

    def readback(self, owner, state):
        return {'gauge_length_mm': state.current_experiment_spec['gauge_length_mm']}


async def make_case(tmp_path, monkeypatch):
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

    base, candidate, inputs = fixture()
    candidate.protocol.endpoints[0].metric = 'peak_force_n'
    candidate.protocol.endpoints[0].method = 'peak_force.v1'
    inputs['setup'] = {'gauge_length_mm': 20.0}
    inputs['objective'] = {'metrics': [{'metric': 'peak_force_n', 'unit': 'N', 'method': 'peak_force.v1'}]}
    state = OrchestratorState(run_id='fixture-run', experiment_id='fixture-specimen',
                             active_session_id='fixture-session', mode=Mode.TEST,
                             active_goal='Maximize coupon peak compression force',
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
          expression={'op': 'metric', 'metric_id': 'peak_force_n'},
          metadata={'experimental_protocols': {'peak_force_n': 'peak_force.v1'}}))
    service.validate(spec.objective_id, 1)
    service.preview(spec.objective_id, 1, [{'observation_id': 'synthetic-preview',
        'metrics': {'peak_force_n': 200.0}, 'fidelity': 'synthetic', 'provenance_refs': ['fixture']}])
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
        agent_registry=SimpleNamespace(names=lambda: ['analysis_agent', 'guardian_agent', 'orchestrator_agent'],
                                      active_names=lambda: ['analysis_agent', 'guardian_agent', 'orchestrator_agent']))
    owner._qualifying_terminal_error_from_trace = lambda: None
    owner._trace = SimpleNamespace(snapshot=lambda: [])
    owner._schedule_post_run_vllm_transition = lambda: None
    events = []
    async def broadcast(event): events.append(event)
    async def emit(**kw): events.append(kw); return kw
    owner._broadcast_event = broadcast; owner.emit_runtime_event = emit
    monkeypatch.setattr(main, 'controller', owner)
    # Only the recorded acquisition is synthetic. Run the actual owner recheck
    # (freshness, source digest, selection and expiry) on every admission.
    import time
    from app import scientific_review, scientific_preflight
    selection = scientific_preflight.MeasurementScope(
        run_id=state.run_id, experiment_id=state.experiment_id, specimen_id='fixture-specimen',
        loop_count=0, objective_hash=env['objective']['objective_hash'])
    snapshot = {'frame': 'recorded-curve'}
    offer = {'operation': 'qm100te.compression', 'units': ['N', 'mm']}
    now = time.time()
    evidence = dict(observed_at=now, expires_at=now+60, evidence_refs=['owner-preflight:' + fingerprint(snapshot)])
    state.run_metadata['availability_reports'] = {'equipment_agent': {
        offer['operation']: dict(**evidence, status='ready', owner_selection=selection.model_dump())}}
    plan = dict(**env['objective'], requirements={'compression_curve': {
        'offer': offer, 'readiness': evidence, 'status': 'ready'}})
    def inventory(*args, include_measurement_plan=False, **kwargs):
        return {base.id: base}, ({**env, 'execution_measurement_plan': deepcopy(plan)}
                                  if include_measurement_plan else env), []
    monkeypatch.setattr(route_authoring, 'inventory', inventory)
    monkeypatch.setattr(scientific_review, 'measurement_plan', lambda *a: deepcopy(plan))
    monkeypatch.setattr(scientific_preflight, 'owner_sources', lambda *a: (
        {'compression_curve': offer}, {'compression_curve': snapshot}))
    # Recorded owner inventory is the fixture boundary; scope hashing and restoration are real.
    monkeypatch.setattr(inverse_route, '_inputs', lambda *a, **kw: deepcopy(inputs))
    monkeypatch.setattr(planning_dialogue, 'dialogue_for', lambda c: SimpleNamespace(values=lambda: inputs['setup']))
    return SimpleNamespace(owner=owner, draft=draft, inputs=inputs, store=store, service=service,
                           base=base, root=root, events=events, pending=pending)


def request(case, approval_id=None):
    body = {'mode': 'test', 'reviewed_plan': {'session_id': 'fixture-session', 'review_digest': case.draft['digest']}}
    if approval_id: body['reviewed_plan']['approval_id'] = approval_id
    return body


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_existing_run_entry_requires_separately_approved_exact_numeric_binding(tmp_path, monkeypatch):
    from app import main
    c = await make_case(tmp_path, monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        response = await client.post('/api/run/start', json=request(c))
        assert response.status_code == 200, response.text
        review = response.json()
        assert review['status'] == 'awaiting_approval' and not review['ok']
        assert review['contract']['setup']['values'] == {'gauge_length_mm': 20.0}
        assert review['contract']['objective']['expression'] == {'op': 'metric', 'metric_id': 'peak_force_n'}
        assert review['contract']['protocols'][0]['unit'] == 'N'
        assert c.owner._run_task is None


def recording_handlers(case, monkeypatch, *, unknown=False):
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    from graphs.schema import load_module_config
    owner = case.owner
    calls = []
    owner._logger_bundle.logger = SimpleNamespace(_jsonl_path=case.root / 'events.jsonl')
    owner._execution_orchestrator_settings = {}
    owner._execution_module_configs = {name: load_module_config(Path('graphs/modules') / name / 'module.yaml').model_dump(mode='json')
                                       for name in ('analysis', 'guardian')}
    owner._run_owner_catalog = lambda: SimpleNamespace(describe=lambda *a: [])
    async def publication(loop): return False
    owner._resume_design_publication = publication
    async def emit(self, **kw): case.events.append(kw)
    def handler(self, stage):
        async def recorded(runtime_state):
            state = runtime_state['state']
            assert state.run_metadata['runtime_approvals']['reviewed_run']['status'] == 'approved'
            if stage == Stage.ANALYSIS:
                active = case.service.compiled_for_run(state.run_id)
                calls.append({'handler': 'agent.analysis_agent', 'run_id': state.run_id,
                    'session_id': state.active_session_id, 'specimen': deepcopy(state.current_experiment_spec),
                    'objective_hash': active.objective_hash, 'objective': active.spec.expression,
                    'unit': active.registry.get('peak_force_n').unit,
                    'graph_digest': state.run_metadata['reviewed_run']['graph_digest']})
                if unknown:
                    state.stage = Stage.ERROR
                    raise TimeoutError('synthetic interrupted handler')
                state.stage = Stage.GUARDIAN
            else:
                state.stage = Stage(self._graph_config.next_stage('guardian', guardian_decision='stop'))
            return {'state': state}
        return recorded
    monkeypatch.setattr(LangGraphRunLoop, '_make_agent_node', handler)
    monkeypatch.setattr(LangGraphRunLoop, '_emit', emit)
    return calls


async def approve(client, case):
    response = await client.post('/api/run/start', json=request(case))
    assert response.status_code == 200, response.text
    approval_id = response.json()['approval_id']
    response = await client.post(f'/api/runs/fixture-run/approvals/{approval_id}/resolve',
                                 json={'decision': 'approved', 'operator': 'fixture-operator'})
    assert response.status_code == 200, response.text
    return approval_id


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_same_approved_numbers_reach_actual_run_loop_once_without_new_ids(tmp_path, monkeypatch):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    calls = recording_handlers(case, monkeypatch)
    state = case.owner._state
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        approval_id = await approve(client, case)
        assert not calls and case.owner._run_task is None
        responses = await asyncio.gather(*[client.post('/api/runtime/start', json=request(case, approval_id)) for _ in range(2)])
        assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
        await asyncio.wait_for(case.owner._run_task, timeout=5)
        assert case.owner._state is state and state.stage == Stage.COMPLETE
        assert len(calls) == 1
        assert any(e['event_type'] == 'guardian.gate' and e['payload']['guardian_gate']['decision'] == 'allow' for e in case.events)
        (tmp_path / 'approved_run_trace.json').write_text(json.dumps({'calls': calls, 'events': [e['event_type'] for e in case.events], 'claim': json.loads((case.root / 'recovery/reviewed-run-claim.json').read_text())}, indent=2))
        assert calls[0]['specimen'] == {'specimen_id': 'fixture-specimen', 'gauge_length_mm': 20.0}
        assert calls[0]['objective'] == {'op': 'metric', 'metric_id': 'peak_force_n'} and calls[0]['unit'] == 'N'
        assert calls[0]['run_id'] == 'fixture-run' and calls[0]['session_id'] == 'fixture-session'
        assert [e['event_type'] for e in case.events if e['event_type'] in {'run_start', 'run_complete'}] == ['run_start', 'run_complete']
        assert not (state.run_metadata.get('device_jobs'))
        # A restored idle state cannot erase the durable claim or rerun this effect.
        restored = OrchestratorState.model_validate_json(state.model_dump_json())
        restored.stage = Stage.IDLE
        restored.run_metadata.pop('reviewed_run')
        case.owner._state = restored
        case.owner._active_graph_config_path = tmp_path / 'base.yaml'
        result = await client.post('/api/run/start', json=request(case, approval_id))
        assert result.status_code == 409 and 'claimed' in result.text
        assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('mutation', ['review', 'unit', 'objective', 'receipt', 'setup_value', 'missing_setup',
                                     'missing_objective', 'unapproved_objective', 'readiness', 'session', 'goal', 'graph',
                                     'measurement_report'])
async def test_changed_or_missing_authority_cannot_reuse_execution_approval(tmp_path, monkeypatch, mutation):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    calls = recording_handlers(case, monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        aid = await approve(client, case)
        body = request(case, aid)
        if mutation == 'review': body['reviewed_plan']['review_digest'] = fingerprint('past-review')
        if mutation == 'unit': case.draft['inverse_design']['proposed_protocol']['endpoints'][0]['unit'] = 'MPa'
        if mutation == 'objective':
            spec = case.service.store.load_spec('fixture-objective', 1)
            path = case.service.store._artifact_path(spec.objective_id, 1, 'spec')
            data = json.loads(path.read_text()); data['direction'] = 'minimize'; path.write_text(json.dumps(data))
        if mutation == 'receipt':
            case.owner._state.run_metadata['experimental_setup_snapshot']['blocks'][0]['receipts']['analysis_agent']['status'] = 'unknown'
        if mutation == 'setup_value': case.owner._state.current_experiment_spec['gauge_length_mm'] = 30.0
        if mutation == 'missing_setup': case.owner._state.run_metadata.pop('experimental_setup_snapshot')
        if mutation == 'missing_objective':
            case.service.store.bindings_path.write_text('{}')
        if mutation == 'unapproved_objective':
            p = case.service.store.decisions_path
            p.write_text('\n'.join(line for line in p.read_text().splitlines() if json.loads(line).get('action') != 'approve') + '\n')
        if mutation == 'readiness': case.inputs['capabilities']['analysis']['state'] = 'stale'
        if mutation == 'measurement_report':
            case.owner._state.run_metadata['availability_reports']['equipment_agent'].clear()
        if mutation == 'session': body['reviewed_plan']['session_id'] = 'foreign-session'
        if mutation == 'goal': case.owner._state.active_goal = 'A changed goal'
        if mutation == 'graph':
            from graphs.version_store import GraphVersionStore
            changed = case.base.model_copy(deep=True); changed.version = 'changed'
            GraphVersionStore(tmp_path / 'base.yaml', tmp_path / 'versions').write_active(changed.model_dump(mode='json'))
        result = await client.post('/api/run/start', json=body)
        assert result.status_code == 409, result.text
        assert not calls and case.owner._run_task is None


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_stale_resolution_denial_and_unsupported_modes_cannot_start(tmp_path, monkeypatch):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        first = (await client.post('/api/run/start', json=request(case))).json()
        assert (await client.post('/api/run/start', json=request(case, first['approval_id']))).status_code == 409
        case.owner._state.active_goal = 'edited while review was visible'
        result = await client.post(f"/api/runs/fixture-run/approvals/{first['approval_id']}/resolve",
                                  json={'decision': 'approved'})
        assert result.status_code == 409
        assert case.owner._state.run_metadata['runtime_approvals']['reviewed_run']['status'] == 'pending'
        case.owner._state.active_goal = 'Maximize coupon peak compression force'
        result = await client.post(f"/api/runs/fixture-run/approvals/{first['approval_id']}/resolve",
                                  json={'decision': 'rejected'})
        assert result.status_code == 200 and case.owner._state.stage == Stage.IDLE
        assert (await client.post('/api/run/start', json=request(case, first['approval_id']))).status_code == 409
        for field, value in [('mode', 'live'), ('goal', 'override'), ('backend', 'openai'), ('fault', 'arbitrary')]:
            body = request(case); body[field] = value
            assert (await client.post('/api/run/start', json=body)).status_code == 409
        body = request(case); body['reviewed_plan']['numerical_override'] = 42
        assert (await client.post('/api/run/start', json=body)).status_code == 422
        assert case.owner._run_task is None


def test_durable_claim_rejects_a_second_process_after_unknown_outcome(tmp_path):
    import os
    import subprocess
    import sys
    run = tmp_path / 'fixture-run'; run.mkdir()
    code = "from app.run_recovery import claim_recovery; from pathlib import Path; import sys; claim_recovery(Path(sys.argv[1]), 'reviewed-run-claim.json', {'run_id':'fixture-run','status':'unknown'})"
    first = subprocess.run([sys.executable, '-S', '-c', code, str(run)], env=os.environ.copy(), capture_output=True, timeout=10)
    second = subprocess.run([sys.executable, '-S', '-c', code, str(run)], env=os.environ.copy(), capture_output=True, timeout=10)
    assert first.returncode == 0, first.stderr
    assert second.returncode != 0 and b'FileExistsError' in second.stderr


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('mistake', ['unit', 'method', 'missing_metric', 'unbound_operation', 'unbacked_number'])
async def test_validly_sealed_but_incompatible_scientific_plan_is_held(tmp_path, monkeypatch, mistake):
    from app import main
    from app.inverse_route import _effective_parent
    from graphs.agent_route_preview import compile_agent_route
    case = await make_case(tmp_path, monkeypatch)
    route = _effective_parent(case.draft, 'orchestrator_agent')
    if mistake == 'unit': route.protocol.endpoints[0].unit = 'MPa'
    if mistake == 'method': route.protocol.endpoints[0].method = 'invented.v1'
    if mistake == 'missing_metric': route.protocol.endpoints[0].metric = 'another_metric'
    if mistake == 'unbound_operation':
        route.steps[1].operation = 'synthetic_operation'
        case.inputs['capabilities']['analysis']['operations'] = ['synthetic_operation']
    if mistake == 'unbacked_number': case.inputs['setup']['gauge_length_mm'] = 99.0
    rec = case.draft['inverse_design']
    rec.update(proposed_protocol=route.protocol.model_dump(exclude_none=True),
               proposed_itinerary=[s.model_dump(exclude_none=True) for s in route.steps],
               response_digest=fingerprint(route.model_dump(exclude_none=True)), inputs_digest=fingerprint(case.inputs))
    case.draft['authored_graph'] = compile_agent_route(route, case.inputs)
    case.draft['digest'] = fingerprint({k: v for k, v in case.draft.items() if k != 'digest'})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        result = await client.post('/api/run/start', json=request(case))
        assert result.status_code == 409, result.text
        assert not case.owner._state.run_metadata.get('runtime_approvals')
        assert case.owner._run_task is None


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('hold', ['pause', 'stop', 'guardian', 'outside_boundary', 'foreign_graph'])
async def test_existing_safety_and_disconnected_boundary_remain_authoritative(tmp_path, monkeypatch, hold):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    route = '/api/run/start'
    if hold == 'pause': case.owner._state.is_paused = True
    if hold == 'stop': case.owner._state.safe_stop_requested = True
    if hold == 'guardian': case.owner._state.run_metadata['guardian_gates'] = [{'decision': 'block'}]
    if hold == 'outside_boundary': monkeypatch.delenv('AX4LAB_DISCONNECTED_LAB')
    if hold == 'foreign_graph': route = '/api/graphs/wrong-contract/run'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        result = await client.post(route, json=request(case))
        assert result.status_code == 409, result.text
        assert case.owner._run_task is None


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('change', ['specimen', 'approval', 'experiment_id'])
async def test_edit_between_claim_and_scheduled_loop_is_held_without_replay(tmp_path, monkeypatch, change):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    calls = recording_handlers(case, monkeypatch)
    from app.controller import MainController
    entered = asyncio.Event(); release = asyncio.Event()
    async def deferred_loop():
        entered.set()
        await release.wait()
        await MainController._run_live_or_test(case.owner)
    case.owner._run_live_or_test = deferred_loop
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        aid = await approve(client, case)
        result = await client.post('/api/run/start', json=request(case, aid))
        assert result.status_code == 200
        await entered.wait()
        if change == 'specimen': case.owner._state.current_experiment_spec['gauge_length_mm'] = 10.0
        if change == 'approval': case.owner._state.run_metadata['runtime_approvals']['reviewed_run']['status'] = 'cancelled'
        if change == 'experiment_id': case.owner._state.experiment_id = 'changed-specimen'
        release.set()
        with pytest.raises(ValueError, match='before loop entry'):
            await case.owner._run_task
        assert calls == []
        case.owner._state.current_experiment_spec['gauge_length_mm'] = 20.0
        case.owner._state.experiment_id = 'fixture-specimen'
        case.owner._state.run_metadata['runtime_approvals']['reviewed_run']['status'] = 'approved'
        case.owner._active_graph_config_path = tmp_path / 'base.yaml'
        case.owner._state.run_metadata.pop('reviewed_run')
        retry = await client.post('/api/run/start', json=request(case, aid))
        assert retry.status_code == 409 and 'claimed' in retry.text


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_interrupted_recorded_handler_never_repeats_after_restore(tmp_path, monkeypatch):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    calls = recording_handlers(case, monkeypatch, unknown=True)
    async def inert_escalation(payload):
        case.events.append({'event_type': 'recorded_terminal_error', 'payload': payload})
        case.owner._state.is_paused = True
    # Terminal notification is an external boundary too; it may only be recorded here.
    case.owner._escalate_terminal_error = inert_escalation
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        aid = await approve(client, case)
        assert (await client.post('/api/run/start', json=request(case, aid))).status_code == 200
        with pytest.raises(TimeoutError, match='interrupted handler'):
            await case.owner._run_task
        assert len(calls) == 1
        restored = OrchestratorState.model_validate_json(case.owner._state.model_dump_json())
        restored.stage = Stage.IDLE; restored.is_paused = False
        restored.run_metadata.pop('reviewed_run')
        case.owner._state = restored
        case.owner._active_graph_config_path = tmp_path / 'base.yaml'
        result = await client.post('/api/run/start', json=request(case, aid))
        assert result.status_code == 409 and 'claimed' in result.text
        assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_legacy_run_request_keeps_its_existing_start_contract(monkeypatch):
    from app import main
    calls = []
    async def legacy(**kw): calls.append(kw); return {'ok': True, 'legacy': True}
    monkeypatch.setattr(main, 'controller', SimpleNamespace(start=legacy))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        result = await client.post('/api/run/start', json={'mode': 'test', 'goal': 'legacy caller'})
        assert result.json() == {'ok': True, 'legacy': True}
        assert calls == [dict(mode=Mode.TEST, goal='legacy caller', backend=None, fault='none', fault_stage='')]
