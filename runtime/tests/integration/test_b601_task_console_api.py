"""Existing Tasks are called by identity through the AX4LAB Device Bridge."""
import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI

from device_bridges.lerobot import task_console

PREFIX = '/api/lerobot/b601'
OWNER = 'http://127.0.0.1:8787'
AX4LAB = 'http://127.0.0.1:7861'
TASK = {'id': 'table_pick', 'name': 'Table pick', 'root': {'type': 'Wait'}}
SAVED = {'task': TASK, 'revision': 8, 'archived_at': None}
RUN = {'id': 'run-1', 'task_id': TASK['id'], 'revision': 8, 'status': 'STARTING'}
PAYLOAD = {'task_id': TASK['id'], 'revision': 8, 'mode': 'planning'}


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    from dataclasses import replace
    from app import main
    monkeypatch.setattr(main, 'RUNTIME_PATHS', replace(main.RUNTIME_PATHS, memory_root=tmp_path / 'memory'))
    requests = []
    responses = {
        ('GET', '/api/connector'): (200, {'api_version': 1, 'mode': 'planning'}),
        ('GET', '/api/status'): (200, {'backend': {'mode': 'planning'}, 'active_run': RUN}),
        ('GET', '/api/tasks'): (200, {'tasks': [{'id': TASK['id'], 'revision': 8}]}),
        ('GET', '/api/tasks/table_pick'): (200, SAVED),
        ('GET', '/api/session'): (200, {'token': 'connector-only-token'}),
        ('POST', '/api/runs'): (200, RUN),
        ('GET', '/api/runs'): (200, {'runs': [RUN]}),
        ('GET', '/api/runs/run-1'): (200, RUN),
        ('POST', '/api/runs/run-1/cancel'): (200, {**RUN, 'status': 'CANCELING'}),
        ('GET', '/api/grasp/stls'): (200, {'active_id': 'stl1', 'items': [{'id': 'stl1', 'name': 'gyroid.stl'}]}),
    }

    def upstream(request):
        requests.append(request)
        status, data = responses.get((request.method, request.url.path), (404, {'error': 'Not found.'}))
        if isinstance(data, Exception):
            raise data
        return httpx.Response(status, json=data)

    monkeypatch.setattr(task_console, '_client', lambda: httpx.AsyncClient(
        base_url=OWNER, transport=httpx.MockTransport(upstream)))
    app = FastAPI()
    app.include_router(task_console.router)

    def send(method, path, *, peer='127.0.0.1', base=AX4LAB, **kwargs):
        async def perform():
            transport = httpx.ASGITransport(app=app, client=(peer, 12000))
            async with httpx.AsyncClient(transport=transport, base_url=base) as client:
                return await client.request(method, PREFIX + path, **kwargs)
        return asyncio.run(perform())

    return send, requests, responses


def test_lists_and_reads_original_task_revisions(bridge):
    send, requests, _ = bridge
    assert send('GET', '/tasks?archived=all').json() == {'tasks': [{'id': TASK['id'], 'revision': 8}]}
    assert requests[-1].url.params['archived'] == 'all'
    assert send('GET', '/tasks/table_pick').json() == SAVED
    assert send('GET', '/tasks/missing').status_code == 404
    assert send('GET', '/tasks/bad%20id').status_code == 422
    assert send('GET', '/connector').json()['api_version'] == 1
    assert send('GET', '/status').json()['active_run'] == RUN
    assert requests[-1].headers['X-AX4LAB-Target'] == 'physical'
    assert send('GET', '/grasp-target').json() == {'name': 'gyroid.stl'}
    assert all(request.method == 'GET' for request in requests)


def test_start_and_cancel_use_the_same_upstream_run(bridge):
    send, requests, _ = bridge
    started = send('POST', '/runs', json=PAYLOAD, headers={'Origin': AX4LAB})
    assert started.json() == RUN
    assert 'connector-only-token' not in started.text
    assert [request.url.path for request in requests] == ['/api/session', '/api/runs']
    assert requests[1].headers['X-Rebot-Token'] == 'connector-only-token'
    assert json.loads(requests[1].content) == PAYLOAD
    assert send('GET', '/runs').json() == {'runs': [RUN]}
    assert send('GET', '/runs/run-1').json() == RUN
    assert send('POST', '/runs/run-1/cancel').json()['status'] == 'CANCELING'
    assert json.loads(requests[-1].content) == {}


@pytest.mark.parametrize('kwargs', [
    {'peer': '192.0.2.2'}, {'base': 'http://console.example'},
    {'headers': {'Origin': 'http://127.0.0.1:9999'}},
    {'headers': {'Sec-Fetch-Site': 'cross-site'}},
])
def test_bridge_cannot_bypass_local_effect_boundary(bridge, kwargs):
    send, requests, _ = bridge
    assert send('POST', '/runs', json=PAYLOAD, **kwargs).status_code == 403
    assert requests == []


@pytest.mark.parametrize('change', [{'revision': True}, {'revision': 0}, {'revision': '8'},
    {'task_id': '../different'}, {'mode': 'automatic'}, {'xml': '<BehaviorTree/>'}])
def test_run_accepts_only_explicit_saved_identity_revision_and_mode(bridge, change):
    send, requests, _ = bridge
    assert send('POST', '/runs', json={**PAYLOAD, **change}).status_code == 422
    assert requests == []


def test_retains_conflict_and_does_not_retry_uncertain_dispatch(bridge):
    send, requests, responses = bridge
    responses['POST', '/api/runs'] = (409, {'error': 'Task changed. Save or reload it before running.'})
    reply = send('POST', '/runs', json=PAYLOAD)
    assert reply.status_code == 409
    assert reply.json() == {'detail': 'Task changed. Save or reload it before running.'}
    responses['POST', '/api/runs'] = (0, httpx.ReadTimeout('Lost acknowledgement'))
    reply = send('POST', '/runs', json=PAYLOAD)
    assert reply.status_code == 504
    assert 'Check run status' in reply.json()['detail']
    # An ambiguous timeout stays reserved within this workcell.
    blocked = send('POST', '/runs', json=PAYLOAD)
    assert blocked.status_code == 409 and blocked.json()['detail'] == 'WORKCELL_OCCUPIED'
    assert [request.method for request in requests] == ['GET', 'POST', 'GET', 'POST']


def test_physical_status_preserves_single_console_scope(bridge):
    send, requests, responses = bridge
    responses[('GET', '/api/status')] = (200, {'targets': {'isaac': {}},
        'backend': {'mode':'planning','environment':'physical'}, 'active_run':None})
    response = send('GET','/status')
    assert response.json() == {'backend': {'mode':'planning','environment':'physical'}, 'active_run':None}
    assert requests[-1].headers['X-AX4LAB-Target'] == 'physical'
