"""Negative integration only: never invent an approved specimen handoff."""
import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest

from test_cas_mass_api import cas
from test_native_reviewed_cycle import isolated


@pytest.mark.asyncio
async def test_native_api_and_dispatcher_hold_missing_evidence(cas, isolated):
    # The CAS fixture installs physical/process denial before app import; no lifespan runs.
    # Install a fresh controller as well: an earlier graph may own the context callback.
    from tools.repository_layout.sandbox import require_boundary
    require_boundary()
    from app import main
    from orchestrator.state import Mode, Stage
    owner = main.controller
    state = owner._state
    state.mode = Mode.TEST
    state.active_goal = 'Measure coupon compression force over an explicitly reviewed loading window'
    original_ids = (state.run_id, state.experiment_id, state.active_session_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://127.0.0.1') as client:
        denied = await client.post('/api/run/start', json={'mode':'test', 'reviewed_plan':{
            'session_id':state.active_session_id, 'review_digest':'0'*64}})
        assert denied.status_code == 409, denied.text
        assert owner._run_task is None
        missing = await client.post('/api/serial/profiles/'+'f'*32+'/mass-window', json=cas['payload'])
        assert missing.status_code == 404 and missing.json()['detail']['code'] == 'not_found', missing.text
    # A separately seeded synthetic checkpoint tests the installed dispatcher, not an approved Run.
    owner._active_graph_config_path = Path('graphs/configs/utm_test_flow.yaml').resolve()
    state.stage = Stage.EQUIPMENT
    events = []
    async def collect(event): events.append(event)
    loop = owner._new_execution_run_loop(interval_seconds=0, on_event=collect)
    await asyncio.wait_for(loop.step(), 15)
    assert state.stage != Stage.ANALYSIS
    assert not state.experiment_evaluations
    assert original_ids == (state.run_id, state.experiment_id, state.active_session_id)
    assert not state.run_metadata.get('analysis_mass_receipt')
    post_gates = [event['payload']['guardian_gate'] for event in events
                  if event.get('type') == 'guardian.gate' and event['payload']['guardian_gate']['phase'] == 'post']
    assert any(gate['decision'] == 'block' and gate['reason_code'] == 'UTM_MACRO_MISMATCH' for gate in post_gates)
    assert state.run_metadata['equipment_result']['mode'] == 'simulator'
    assert not any(event.get('type') == 'execution.node.started' and event.get('payload', {}).get('module_id') in {'analysis','bo'} for event in events)
    trace = {'scope':'Separate API rejection and native checkpoint, not an end-to-end successful Run',
             'run_response':denied.json(), 'stage':state.stage.value, 'paused':state.is_paused,
             'events':events, 'state_metadata':state.run_metadata,
             'approved_run_started':False, 'cas_transport_writes':cas['transport'].sent}
    if output := os.environ.get('AX4LAB_VERIFICATION_OUTPUT'):
        (Path(output)/'native_dispatch_trace.json').write_text(json.dumps(trace, indent=2, default=str))
