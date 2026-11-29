from types import SimpleNamespace
import json

from utils.equipment_profiles import EquipmentProfileStore, EquipmentProfileRegistry
from utils.equipment_skill_runtime import EquipmentSkillRegistry


def test_registered_metadata_selects_exact_profile_without_changing_packages(tmp_path):
    from app.equipment_skill_selection import planning_skills, skill_rows
    store = EquipmentProfileStore(tmp_path)
    a = store.create('Compression A', manufacturer='Test maker', model='Fixture A')
    b = store.create('Compression B')
    registry = EquipmentSkillRegistry(tmp_path / 'equipment_skills')
    for profile, skill, version, enabled in [(a,'measure-a','1.0.0',True), (b,'measure-b','2.0.0',True), (a,'draft','1.0.0',True), (a,'disabled','1.0.0',False)]:
        location = registry.root / skill / version
        location.mkdir(parents=True)
        (location/'manifest.json').write_text(json.dumps({'skill_id':skill,'version':version,'name':'Measure','target_profile':profile.profile_id,'enabled':enabled,'lifecycle':'draft' if skill=='draft' else 'deployed','deployment':{'secret':'fixture-private'}}))
    profiles = EquipmentProfileRegistry.default(memory_root=tmp_path)
    manifests = registry.list()
    rows = skill_rows(manifests,profiles)
    assert len(rows)==4 and all('equipment' not in m for m in manifests)
    assert next(x for x in rows if x['skill_id']=='measure-a')['equipment']['model']=='Fixture A'
    assert next(x for x in rows if x['skill_id']=='measure-b')['equipment']['model'] is None
    orphan = skill_rows([{'target_profile':'missing'}], profiles)[0]
    assert orphan['equipment'] is None
    packet = planning_skills(registry,profiles)
    assert [x['skill_id'] for x in packet['skills']]==['measure-a','measure-b']
    assert packet['profiles'][a.profile_id]['manufacturer']=='Test maker'
    assert packet['profiles'][b.profile_id]['label']=='Compression B'
    assert 'fixture-private' not in json.dumps(packet) and 'ready' not in packet and registry.list()==manifests
    assert planning_skills(registry,profiles,scan_limit=1)['complete'] is False


def test_genuine_route_packet_has_reference_only_catalog(tmp_path):
    from app import route_equipment
    from agents.core.orchestrator.experiment_route import route_inference_packet
    from utils.equipment_profiles import EquipmentProfileRegistry
    paths = SimpleNamespace(memory_root=tmp_path)
    ctx = SimpleNamespace(paths=paths)
    c=SimpleNamespace(_deps=SimpleNamespace(agent_context=ctx,paths=paths,agent_registry=SimpleNamespace(active_names=lambda:['equipment_agent'])))
    ref=route_equipment.skill_references(c)
    assert ref['skills']==[] and ref['authority']=='selection_only' and not (tmp_path/'equipment_skills').exists()
    inputs={'equipment':{'mode':'test','devices':[], 'skill_catalog':ref}}
    packet=route_inference_packet('Which instrument?',inputs,response_format=SimpleNamespace(schema={}))
    assert packet['inputs']['equipment']['skill_catalog']==ref
    assert not packet['inputs']['equipment']['devices']
