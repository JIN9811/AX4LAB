from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json

import httpx
import pytest

from orchestrator.approval_binding import fingerprint
from test_approved_run_binding import make_case, request, approve, recording_handlers


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_reviewed_numeric_values_propose_setup_without_application_or_new_run(tmp_path, monkeypatch):
    from app import main
    case = await make_case(tmp_path, monkeypatch)
    # The host's registered descriptor supplies units, never model prose.
    catalog = case.owner._planning_setup_catalog()
    original = catalog.describe
    def describe(*args):
        rows = original(*args)
        rows[0]['setup']['fields'][0]['unit'] = 'mm'
        return rows
    catalog.describe = describe
    before = case.owner._state.model_dump()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://offline') as client:
        result = await client.post('/api/planning/setup/actions', json={
            'action': 'propose_reviewed', 'session_id': 'fixture-session', 'review_digest': case.draft['digest']})
        assert result.status_code == 200, result.text
        body = result.json()
        assert body['status'] == 'draft_only' and len(body['proposals']) == 1
        p = case.store.proposal(body['proposals'][0]['proposal_id'])
        assert p['status'] == 'draft' and p['values'] == {'fixture.gauge': 20.0}
        assert p['validation']['source']['review_digest'] == case.draft['digest']
        assert p['validation']['source']['units'] == {'fixture.gauge': 'mm'}
        assert case.owner._state.model_dump() == before and case.owner._run_task is None
        assert (await client.post('/api/run/start', json=request(case))).status_code == 409


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_readonly_preflight_checks_namespace_not_optional_lab_app(tmp_path, monkeypatch):
    from app.scientific_preflight import MeasurementScope, require_scope
    case = await make_case(tmp_path, monkeypatch)
    service = case.service
    scope = MeasurementScope(run_id='fixture-run', experiment_id='fixture-specimen', specimen_id='fixture-specimen',
        loop_count=0, objective_hash=service.compiled_for_run('fixture-run').objective_hash)
    # The optional legacy laboratory app is absent; existing owner readiness is still inspectable.
    require_scope(case.owner, scope)
    monkeypatch.delenv('AX4LAB_DISCONNECTED_LAB')
    with pytest.raises(ValueError): require_scope(case.owner, scope)


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('fault',['', 'missing_mass', 'foreign_mass', 'unstable_mass', 'short_curve'])
async def test_one_approved_run_records_virtual_curve_same_specimen_sea_then_holds(tmp_path, monkeypatch, fault):
    import asyncio
    from app import main
    from orchestrator.state import Stage, OrchestratorState
    from virtual_cycle_fixture import sea_case, prepare_devices, receive_channel, reseal, archive, recording_cycle
    c = prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
            preflight = f'/api/equipment/profiles/{c.profile_id}/preflight'
            denied = await client.post(preflight,json={'measurement_scope':c.scope})
            assert denied.status_code == 409
            receive_channel(c)
            # The legacy stage adapter also supplies the new real CAS receipt contract.
            from test_analysis_cas_handoff import frames
            c.owner._state.current_experiment_spec['cas_measurement_window'] = {
                **{k:c.scope[k] for k in ('run_id','experiment_id','specimen_id','loop_count')}, 'selection':frames(c)}
            ready = await client.post(preflight,json={'measurement_scope':c.scope})
            assert ready.status_code == 200, ready.text
            assert c.measurement_plan()['status'] == 'ready_for_review', c.measurement_plan()['holds']
            assert not c.transport.sent
            reseal(c)
            archive(c)
            mass = dict(run_id='fixture-run',specimen_id='fixture-specimen',cycle=0,unit='g',tare=[2.,2.,2.],gross=[14.5,14.5,14.5])
            if fault=='missing_mass': mass=None
            if fault=='foreign_mass': mass['specimen_id']='different-specimen'
            if fault=='unstable_mass': mass['gross'][-1]=15.
            trace = recording_cycle(c,monkeypatch,mass,short_curve=fault=='short_curve')
            review = await client.post('/api/run/start',json=request(c))
            assert review.status_code == 200,review.text
            assert review.json()['status'] == 'awaiting_approval'
            assert review.json()['contract']['source_context']=={'design':c.plan['design'],'sea':c.plan['sea']}
            assert not trace['commands'] and c.owner._run_task is None
            aid=review.json()['approval_id']
            approved=await client.post(f'/api/runs/fixture-run/approvals/{aid}/resolve',json={'decision':'approved','operator':'fixture-operator'})
            assert approved.status_code == 200,approved.text
            assert not trace['commands']
            started=await client.post('/api/run/start',json=request(c,aid))
            assert started.status_code == 200,started.text
            trace['review']={'approval_id':aid,'review_digest':c.draft['digest'],
                'contract_digest':started.json()['contract_digest'],'source_context':review.json()['contract']['source_context']}
            trace['profile_contract']=c.profile_contract
            trace['stage_adapters']='Explicit test-only composition; no live model or normal Analysis mass integration'
            await asyncio.wait_for(c.owner._run_task,5)
            assert not c.transport.sent
            assert c.owner._state.run_id=='fixture-run' and c.owner._state.active_session_id=='fixture-session'
            assert trace['hold'], trace
            if fault in ('missing_mass','foreign_mass','unstable_mass'):
                assert not trace['commands'] and 'observation' not in trace
            else:
                assert len(trace['commands'])==1,trace
                assert trace['commands'][0]['experiment_id']=='fixture-specimen'
                assert trace['commands'][0]['session_id']=='fixture-session'
                assert trace['completion']['actuation_performed'] is False
                if fault=='short_curve':
                    assert 'full approved' in trace['hold'] and 'observation' not in trace
                else:
                    obs=trace['observation']
                    assert obs['loading_work_j']==pytest.approx(1.)
                    assert obs['mass']['g']==pytest.approx(12.5)
                    assert obs['evaluation']['score']==pytest.approx(.08) and obs['unit']=='J/g'
                    assert obs['evaluation']['fidelity']=='synthetic'
                    assert trace['hold']=='BO_EXACT_OBJECTIVE_OBSERVATION_REQUIRED'
                    assert c.owner._state.stage == Stage.COMPLETE
                    Path('/snapshot/approved_virtual_cycle_trace.json').write_text(json.dumps(trace,indent=2))
            restored=OrchestratorState.model_validate_json(c.owner._state.model_dump_json())
            restored.stage=Stage.IDLE
            restored.run_metadata.pop('reviewed_run')
            c.owner._state=restored
            c.owner._active_graph_config_path=tmp_path/'base.yaml'
            repeated=await client.post('/api/run/start',json=request(c,aid))
            assert repeated.status_code==409
    finally:
        c.serial.shutdown()


def test_mass_fixture_uses_existing_parser_and_explicit_original_cycle():
    from experiments.disconnected_lab.provenance import verify_mass_fixture
    data=dict(run_id='run',specimen_id='specimen',cycle=0,unit='g',tare=[2.,2.,2.],gross=[14.5,14.5,14.5])
    assert verify_mass_fixture(data,'run','specimen',0)['net_kg']==pytest.approx(.0125)
    for key,value in [('cycle',1),('gross',[14.5,14.5,15.]),('tare',[2.]),('unit','lb'),('gross',[2.,2.,2.])]:
        with pytest.raises(ValueError): verify_mass_fixture({**data,key:value},'run','specimen',0)


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('change',['disconnected','changed_sample','expires'])
async def test_owner_change_after_review_cannot_use_cached_readiness(tmp_path, monkeypatch, change):
    from app import main
    from virtual_cycle_fixture import sea_case, prepare_devices, receive_channel, reseal, archive
    import time
    c=prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
            receive_channel(c)
            ready=await client.post(f'/api/equipment/profiles/{c.profile_id}/preflight',json={'measurement_scope':c.scope})
            assert ready.status_code==200,ready.text
            reseal(c)
            archive(c)
            aid=await approve(client,c)
            if change=='disconnected': c.serial.disconnect(c.balance_id)
            if change=='changed_sample':
                previous=c.serial.latest(c.balance_id)['measurement']['sequence']
                c.transport.queue.put(b'12:00:01 W: 12.6 g\n')
                deadline=time.monotonic()+1
                while c.serial.latest(c.balance_id)['measurement']['sequence']==previous:
                    assert time.monotonic()<deadline
                    time.sleep(.005)
            if change=='expires':
                reports=c.owner._state.run_metadata['availability_reports']['equipment_agent']
                for report in reports.values(): report['expires_at']=time.time()-1
            denied=await client.post('/api/run/start',json=request(c,aid))
            assert denied.status_code==409,denied.text
            assert c.owner._run_task is None and not c.tools.queue_status()['devices'] and not c.transport.sent
    finally:
        if c.owner._run_task is not None:
            c.owner._run_task.cancel()
            import asyncio
            try: await c.owner._run_task
            except (asyncio.CancelledError, Exception): pass
        c.serial.shutdown()


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
async def test_disconnected_owner_after_claim_before_task_entry_never_calls_handler(tmp_path, monkeypatch):
    import asyncio
    from app import main
    from virtual_cycle_fixture import sea_case, prepare_devices, receive_channel, reseal, archive
    c=prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    release=asyncio.Event()
    run=c.owner._run_live_or_test
    async def delayed():
        await release.wait()
        await run()
    c.owner._run_live_or_test=delayed
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
            receive_channel(c)
            assert (await client.post(f'/api/equipment/profiles/{c.profile_id}/preflight',json={'measurement_scope':c.scope})).status_code==200
            reseal(c)
            archive(c)
            aid=await approve(client,c)
            assert (await client.post('/api/run/start',json=request(c,aid))).status_code==200
            c.serial.disconnect(c.balance_id)
            release.set()
            with pytest.raises(ValueError,match='CAS needs a fresh'):
                await asyncio.wait_for(c.owner._run_task,2)
            assert not c.tools.queue_status()['devices'] and not c.transport.sent
            assert (c.root/'recovery/reviewed-run-claim.json').is_file()
            assert (await client.post('/api/run/start',json=request(c,aid))).status_code==409
    finally:
        release.set()
        c.serial.shutdown()


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('fault',['unit_absent','foreign_session','changed_seal','owner_normalization'])
async def test_setup_offer_failure_does_not_mutate_draft_or_run(tmp_path,monkeypatch,fault):
    from app import main
    c=await make_case(tmp_path,monkeypatch)
    catalog=c.owner._planning_setup_catalog()
    original=catalog.describe
    def describe(*a):
        rows=original(*a)
        if fault!='unit_absent': rows[0]['setup']['fields'][0]['unit']='mm'
        return rows
    catalog.describe=describe
    if fault=='owner_normalization': catalog.validate=lambda *a: {'values':{'gauge_length_mm':21.}}
    body=dict(action='propose_reviewed',session_id='fixture-session',review_digest=c.draft['digest'])
    if fault=='foreign_session': body['session_id']='foreign'
    if fault=='changed_seal': c.draft['summary']='unreviewed'
    before=c.store.snapshot()
    state=c.owner._state.model_dump()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
        response=await client.post('/api/planning/setup/actions',json=body)
        assert response.status_code in (409,422),response.text
        assert c.store.snapshot()==before and c.owner._state.model_dump()==state and c.owner._run_task is None


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('mutation',['mesh','revision','missing_archive'])
async def test_approved_sea_cannot_dispatch_changed_design(tmp_path,monkeypatch,mutation):
    from app import main
    from virtual_cycle_fixture import sea_case, prepare_devices, receive_channel, reseal, archive
    c=prepare_devices(await sea_case(tmp_path,monkeypatch),tmp_path,monkeypatch)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://offline') as client:
            receive_channel(c)
            assert (await client.post(f'/api/equipment/profiles/{c.profile_id}/preflight',json={'measurement_scope':c.scope})).status_code==200
            reseal(c);archive(c)
            aid=await approve(client,c)
            root=c.root/'planning'/'fixture-specimen'
            if mutation=='mesh': (root/'specimen.stl').write_bytes(b'changed')
            if mutation=='missing_archive': (root/'experiment_spec.json').unlink()
            if mutation=='revision':
                p=root/'experiment_spec.json';data=json.loads(p.read_bytes());data['design_profile_revision']=2;p.write_text(json.dumps(data))
            response=await client.post('/api/run/start',json=request(c,aid))
            assert response.status_code==409,response.text
            assert c.owner._run_task is None and not c.tools.queue_status()['devices']
    finally: c.serial.shutdown()
