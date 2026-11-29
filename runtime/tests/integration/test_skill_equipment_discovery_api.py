"""Verify a registered instrument reaches selection surfaces and the planning provider boundary."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agents.core.orchestrator.agent import OrchestratorAgent
from app import inverse_route, main
from backends.llm_backend import LLMResponse
from fastapi.testclient import TestClient
from orchestrator.approval_binding import fingerprint
from utils.equipment_profiles import DEFAULT_UTM_PROFILE_ID


def test_profile_to_picker_and_orchestrator_packet(tmp_path, monkeypatch):
    from dataclasses import replace
    paths = replace(main.RUNTIME_PATHS, memory_root=tmp_path)
    monkeypatch.setattr(main, 'RUNTIME_PATHS', paths)
    monkeypatch.setattr(main, 'EQUIPMENT_SKILL_ROOT', tmp_path / 'equipment_skills')
    http = TestClient(main.app)
    created = http.post('/api/equipment/profiles', json={'label':'Bench B', 'model':'Fixture Model B'})
    assert created.status_code == 200
    alternate = created.json()['profile']['profile_id']
    for skill, profile in [('test-force', DEFAULT_UTM_PROFILE_ID), ('test-force-b', alternate)]:
        folder = main.EQUIPMENT_SKILL_ROOT / skill / '1.0.0'
        folder.mkdir(parents=True)
        (folder / 'manifest.json').write_text(json.dumps({'skill_id':skill, 'version':'1.0.0', 'target_profile':profile,
            'name':'Compression', 'lifecycle':'deployed', 'enabled':True, 'deployment':{'endpoint':'secret-fixture'}}))
    listed = http.get('/api/equipment/skills', params={'profile_id':alternate}).json()['skills']
    assert [row['equipment']['model'] for row in listed] == ['Fixture Model B']
    flow = http.get(f'/api/equipment/profiles/{alternate}/skill-flow')
    assert flow.status_code == 200 and flow.json()['skills'] == listed
    knowledge = SimpleNamespace(name='knowledge_agent', get_route_evidence=lambda *a, **k: {'owner':'knowledge_agent','sources':[]})
    registry = SimpleNamespace(active_names=lambda: ['equipment_agent','knowledge_agent'], get=lambda name:knowledge)
    tools = SimpleNamespace(list_tools=lambda: ['equipment.pyautogui.run'])
    steering = SimpleNamespace(paths=paths, tools=tools)
    controller = SimpleNamespace(_deps=SimpleNamespace(paths=paths, agent_context=steering, agent_registry=registry),
                                 _state=SimpleNamespace(mode=SimpleNamespace(value='test')))
    monkeypatch.setattr(inverse_route,'_inputs',lambda *a:{'studies':{}, 'capabilities':{}})
    monkeypatch.setattr(inverse_route,'equipment_for_planning',lambda *a:{'devices':[], 'mode':'test'})
    context = {'study_references':{}}
    inputs, _ = inverse_route._grounded_inputs(controller,context,{},'Which compression instrument?')
    catalog = inputs['equipment']['skill_catalog']
    assert catalog['profiles'][alternate] == listed[0]['equipment']
    assert catalog['profiles'][DEFAULT_UTM_PROFILE_ID]['model'] is None
    assert catalog['profiles'][DEFAULT_UTM_PROFILE_ID]['measurement_contract']['units'] == ['N','mm']
    assert 'measurement_contract' not in catalog['profiles'][alternate]
    reply = LLMResponse(text=json.dumps({'kind':'clarify','language':'en','summary':'Which registered instrument?', 'steps':[]}),
        model='fixture',raw={'ax4lab_delivery':{'provider':'vllm','endpoint':'fixture','model':'fixture'}})
    steering.complete = AsyncMock(return_value=reply)
    actual = asyncio.run(OrchestratorAgent().propose_experiment_route(steering, request='Select a compression instrument', inputs=inputs))
    assert actual.candidate.kind == 'clarify'
    wire = json.loads(steering.complete.await_args.args[1])
    assert wire['inputs']['equipment']['skill_catalog'] == catalog
    assert wire['response_schema']['properties']['equipment_bindings'] == {'const':[]}
    assert 'secret-fixture' not in json.dumps(wire)
    old = {**inputs, 'equipment':{'devices':[], 'mode':'test'}}
    def draft(version, scope):
        return {'inverse_design':{'operator_request':'q','input_contract_version':version,'inputs_digest':fingerprint({**scope,'evidence_bindings':{}})},
                'planning_brief':{'initial_request':'q'}, 'knowledge_evidence':{}}
    for v,scope in [(3,old),(4,inputs)]:
        inverse_route.verify_scope(controller,draft(v,scope),context,{})
    item = main.EQUIPMENT_SKILL_ROOT/'test-force-b/1.0.0/manifest.json'
    item.write_text(json.dumps({**json.loads(item.read_text()),'enabled':False}))
    with pytest.raises(ValueError,match='changed'):
        inverse_route.verify_scope(controller,draft(4,inputs),context,{})
    inverse_route.verify_scope(controller,draft(3,old),context,{})
