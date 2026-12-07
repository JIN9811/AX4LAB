from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.equipment_teaching_api import create_router
from utils.equipment_skill_teaching import TeachingStore


def test_full_api_authoring_roundtrip_has_no_execution_endpoint(tmp_path):
    app = FastAPI()
    async def generate(target, prompt):
        assert target == 'test-model'
        return {'steps': [{'id': 'observe', 'title': 'Observe', 'operation': 'observe', 'arguments': {},
                           'evidence_refs': ['demo']}], 'parameters': [], 'policies': {}, 'branches': [],
                'unresolved': []}, {'model': 'test-model', 'fallback_used': False}
    app.include_router(create_router(TeachingStore(tmp_path), generate, lambda: [{'id': 'test-model'}]))
    client = TestClient(app)
    body = {'scenario': {'title': 'Demo', 'profile_id': 'profile',
            'evidence': [{'id': 'demo', 'kind': 'demonstration', 'content': 'Observe screen'}],
            'operations': [{'id': 'observe', 'description': 'Observe screen'}]},
            'reference': {'operations': [{'id': 'observe', 'arguments': {}}]}}
    response = client.post('/api/equipment/teaching/sessions', json=body)
    assert response.status_code == 201
    session = response.json()
    listed = client.get('/api/equipment/teaching/sessions').json()['sessions']
    assert [row['id'] for row in listed] == [session['id']]
    assert 'reference' not in listed[0]
    root = '/api/equipment/teaching/sessions/' + session['id']
    result = client.post(root + '/generate', json={'expected_revision': 1, 'target': 'test-model'})
    assert result.status_code == 200
    assert result.json()['evaluation']['passed']
    assert result.json()['deployable'] is False
    assert client.get(root + '/attempts/' + result.json()['id']).json()['draft']['steps'][0]['title'] == 'Observe'
    changed = client.post(root + '/coach', json={'expected_revision': 1, 'coaching': {'id': 'c1', 'text': 'Wait.'}})
    assert changed.json()['revision'] == 2
    assert client.post(root + '/generate', json={'expected_revision': 1, 'target': 'test-model'}).status_code == 409
    assert client.post(root + '/execute', json={}).status_code == 404
    assert client.post(root + '/generate', json={'expected_revision': 2, 'target': 'unknown'}).status_code == 422
    assert 'reference' not in client.get(root).json()
