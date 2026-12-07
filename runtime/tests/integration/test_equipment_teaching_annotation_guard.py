import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
import app.main as main
from utils.equipment_skill_runtime import EquipmentSkillRegistry
from utils.equipment_skill_teaching import Scenario, TeachingStore


@pytest.mark.parametrize('case', ['deployed', 'live_bound', 'stale'])
def test_teaching_cannot_overwrite_operational_or_stale_skill(tmp_path, monkeypatch, case):
    registry = EquipmentSkillRegistry(tmp_path/'skills')
    registry.create_draft(recording={'schema':'atr.equipment_recording.v3','recording_id':'demo',
        'status':'saved','events':[{'kind':'key_press','at_ms':1,'key':'esc'}]},
        skill_id='demo',version='1.0.0',target_profile='qm-test',model_snapshot={})
    manifest_path = tmp_path/'skills/demo/1.0.0/manifest.json'
    if case == 'deployed':
        value=json.loads(manifest_path.read_text());value['lifecycle']='deployed';manifest_path.write_text(json.dumps(value))
    before={str(p):p.read_bytes() for p in (tmp_path/'skills').rglob('*.json')}
    teaching=TeachingStore(tmp_path/'teaching')
    session=teaching.create(Scenario.model_validate({'title':'Demo','profile_id':'qm-test',
        'evidence':[{'id':'demo','kind':'demonstration','content':'Press Escape'}],
        'operations':[{'id':'press','description':'Press a key'}]}))
    monkeypatch.setattr(main,'_equipment_skill_registry',lambda:registry)
    monkeypatch.setattr(main,'_equipment_teaching_store',lambda:teaching)
    monkeypatch.setattr(main,'_equipment_skill_model_snapshot',lambda:{})
    flow={'blocks':[{'skill':{'skill_id':'demo','skill_version':'1.0.0'}}]} if case=='live_bound' else {'blocks':[]}
    monkeypatch.setattr(main,'_equipment_skill_flow_store',lambda:SimpleNamespace(get=lambda profile:flow))
    async def annotate(package,**kwargs):
        if case!='stale':pytest.fail('Operational Skill reached model annotation')
        teaching.coach(session['id'],1,{'id':'new','text':'New instruction'})
        return {'steps':[{'step_id':'step-001','label':'Updated'}]},{}
    monkeypatch.setattr(main,'_annotate_equipment_skill_with_selected_model',annotate)
    request=main.EquipmentSkillAnnotationRequest(teaching_session_id=session['id'],teaching_revision=1)
    with pytest.raises(HTTPException) as error:
        asyncio.run(main.post_equipment_skill_annotation('demo','1.0.0',request))
    assert error.value.status_code==409
    assert {str(p):p.read_bytes() for p in (tmp_path/'skills').rglob('*.json')}==before
