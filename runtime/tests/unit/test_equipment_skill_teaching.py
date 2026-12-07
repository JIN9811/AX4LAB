"""Teaching must create source-grounded drafts without deploying or leaking answers."""
import asyncio
import base64
from copy import deepcopy
import json

import pytest

from utils.equipment_skill_teaching import (
    Scenario, ProgressDraft, TeachingStore, build_prompt, evaluate, teaching_context, compose_flow,
)


def scenario():
    return Scenario.model_validate({
        'title': 'Compression demo', 'profile_id': 'qm-test',
        'evidence': [{'id': 'demo', 'kind': 'demonstration', 'content': 'Start, monitor, return.'}],
        'coaching': [
            {'id': 'c1', 'text': 'Restart after failure.'},
            {'id': 'c2', 'text': 'Do not restart; retry return once.', 'supersedes': ['c1']},
        ],
        'operations': [{'id': 'monitor', 'description': 'Observe termination', 'arguments': {}},
                       {'id': 'return', 'description': 'Return to a preset', 'arguments': {'preset': 'integer'}}],
        'policy_definitions': [{'key': 'restart', 'type': 'boolean', 'description': 'Restart application'}],
    })


def draft():
    return ProgressDraft.model_validate({
        'steps': [
            {'id': 'observe', 'title': 'Monitor', 'operation': 'monitor', 'arguments': {}, 'evidence_refs': ['demo']},
            {'id': 'clear', 'title': 'Return', 'operation': 'return', 'arguments': {'preset': 2}, 'evidence_refs': ['c2']},
        ],
        'branches': [{'after': 'observe', 'condition': 'no_contact', 'target': 'clear', 'evidence_refs': ['c2']},
                     {'after': 'clear', 'condition': 'no_contact', 'target': '__stopped__', 'evidence_refs': ['c2']}],
        'policies': {'restart': {'value': False, 'evidence_refs': ['c2']}},
        'parameters': [], 'unresolved': [],
    })


def test_coaching_supersession_is_chronological_and_preserves_audit():
    context = teaching_context(scenario())
    assert [c['id'] for c in context['active_coaching']] == ['c2']
    assert [c['id'] for c in context['coaching_history']] == ['c1', 'c2']
    assert context['superseded_ids'] == ['c1']
    invalid = scenario().model_dump()
    invalid['coaching'][0]['supersedes'] = ['c2']
    with pytest.raises(ValueError, match='earlier'):
        Scenario.model_validate(invalid)


def test_reference_cannot_be_injected_into_source_contract():
    payload = scenario().model_dump() | {'reference': {'secret': 'gold'}}
    with pytest.raises(ValueError):
        Scenario.model_validate(payload)
    prompt = build_prompt(scenario())
    assert 'Do not restart' in prompt['user']
    assert 'reference' not in json.loads(prompt['user'])


@pytest.mark.parametrize('mutation', ['citation', 'route', 'operation', 'policy_type', 'superseded', 'duplicate'])
def test_invalid_drafts_never_get_a_passing_evaluation(mutation):
    d = draft().model_dump()
    if mutation == 'citation': d['steps'][0]['evidence_refs'] = ['invented']
    if mutation == 'route': d['branches'][0]['target'] = 'nonexistent'
    if mutation == 'operation': d['steps'][0]['operation'] = 'shell_execute'
    if mutation == 'policy_type': d['policies']['restart']['value'] = 'false'
    if mutation == 'superseded': d['policies']['restart']['evidence_refs'] = ['c1']
    if mutation == 'duplicate': d['steps'][1]['id'] = 'observe'
    report = evaluate(scenario(), ProgressDraft.model_validate(d), {})
    assert not report['passed']
    assert report['contract_errors']


def test_semantic_evaluation_ignores_names_but_checks_branch_destination_and_values():
    reference = {'operations': [{'id': 'monitor', 'arguments': {}}, {'id': 'return', 'arguments': {'preset': 2}}],
                 'policies': {'restart': False},
                 'branches': [{'after_index': 0, 'condition': 'no_contact', 'target_index': 1},
                              {'after_index': 1, 'condition': 'no_contact', 'terminal': '__stopped__'}]}
    assert evaluate(scenario(), draft(), reference)['passed']
    changed = draft().model_dump()
    changed['steps'][1]['arguments']['preset'] = 3
    report = evaluate(scenario(), ProgressDraft.model_validate(changed), reference)
    assert not report['passed']
    assert any(c['name'] == 'operation_order' and not c['passed'] for c in report['checks'])


def test_reference_stays_private_and_model_failure_is_not_success(tmp_path):
    store = TeachingStore(tmp_path)
    session = store.create(scenario(), reference={'policies': {'restart': False}, 'private_marker': 'never_to_model'})
    seen = []
    async def generate(prompt):
        seen.append(prompt)
        return draft().model_dump(), {'model': 'fixture', 'fallback_used': False}
    result = asyncio.run(store.generate(session['id'], 1, generate))
    assert result['evaluation']['passed']
    assert result['deployable'] is False
    assert 'never_to_model' not in json.dumps(seen)
    assert 'private_marker' not in json.dumps(store.get(session['id']))
    assert store.get(session['id'])['revision'] == 1
    async def broken(prompt):
        raise RuntimeError('model unavailable')
    with pytest.raises(RuntimeError):
        asyncio.run(store.generate(session['id'], 1, broken))
    assert len(store.get(session['id'])['attempts']) == 2
    assert store.get(session['id'])['attempts'][-1]['status'] == 'failed'


def test_coaching_revision_conflict_and_no_live_registry_mutation(tmp_path):
    live = tmp_path / 'live.json'; live.write_text('{"unchanged":true}')
    store = TeachingStore(tmp_path / 'teaching')
    session = store.create(scenario())
    store.coach(session['id'], 1, {'id': 'c3', 'text': 'Use English labels.'})
    with pytest.raises(ValueError, match='revision'):
        store.coach(session['id'], 1, {'id': 'c4', 'text': 'Stale update'})
    assert live.read_text() == '{"unchanged":true}'
    assert store.get(session['id'])['revision'] == 2


def test_empty_reference_is_contract_validation_not_equivalence():
    report = evaluate(scenario(), draft(), None)
    assert report['contract_valid'] is True
    assert report['equivalence_verified'] is False
    assert report['passed'] is False


def test_recorded_images_are_separate_from_text_and_hash_verified():
    import hashlib
    value = scenario().model_dump()
    raw = b'recorded-frame'
    value['images'] = [{'source_id': 'demo', 'mime_type': 'image/png',
                        'data_base64': base64.b64encode(raw).decode(),
                        'sha256': hashlib.sha256(raw).hexdigest()}]
    source = Scenario.model_validate(value)
    prompt = build_prompt(source)
    assert len(prompt['images']) == 1
    assert base64.b64encode(raw).decode() not in prompt['user']
    value['images'][0]['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='hash'):
        Scenario.model_validate(value)


def test_parameter_names_are_bound_to_authorable_api_contract():
    value = scenario().model_dump()
    value['parameter_definitions'] = [{'id': 'speed', 'description': 'Test speed, mm/min'}]
    source = Scenario.model_validate(value)
    d = draft().model_dump()
    d['parameters'] = ['speed_mm_min', 'test_no']
    report = evaluate(source, ProgressDraft.model_validate(d), {})
    assert not report['contract_valid']
    assert any('parameter' in error for error in report['contract_errors'])


def test_commuting_across_a_branch_cannot_change_conditional_execution():
    source = scenario().model_dump()
    source['operations'].append({'id': 'configure', 'description': 'Configure parameters', 'arguments': {}})
    source = Scenario.model_validate(source)
    d = draft().model_dump()
    d['steps'].insert(0, {'id': 'configure', 'title': 'Configure', 'operation': 'configure',
                         'arguments': {}, 'evidence_refs': ['demo']})
    reference = {'operations': [{'id': 'monitor', 'arguments': {}},
                               {'id': 'configure', 'arguments': {}},
                               {'id': 'return', 'arguments': {'preset': 2}}],
                 'operation_dependencies': [[0, 2], [1, 2]],
                 'branches': [{'after_index': 0, 'condition': 'no_contact', 'target_index': 2},
                              {'after_index': 2, 'condition': 'no_contact', 'terminal': '__stopped__'}]}
    report = evaluate(source, ProgressDraft.model_validate(d), reference)
    assert not report['passed']
    assert not report['exact_order_match']
    d['steps'][1], d['steps'][2] = d['steps'][2], d['steps'][1]
    assert not evaluate(source, ProgressDraft.model_validate(d), reference)['passed']


def test_partial_reference_is_not_full_progress_equivalence():
    report = evaluate(scenario(), draft(), {'policies': {'restart': False}})
    assert report['passed']
    assert not report['equivalence_verified']
    assert report['reference_scope'] == 'partial'


def test_independent_preparation_can_commute_without_changing_conditional_paths():
    data = scenario().model_dump()
    data['operations'].extend([{'id':name,'description':name} for name in ('configure_a','configure_b')])
    value = draft().model_dump()
    preparations = [{'id':name,'title':name,'operation':name,'arguments':{},'evidence_refs':['demo']}
                    for name in ('configure_a','configure_b')]
    reference = {'operations':[{'id':s['operation'],'arguments':s['arguments']}
                              for s in preparations + value['steps']],
        'operation_dependencies':[[0,2],[1,2],[2,3]],
        'branches':[{'after_index':2,'condition':'no_contact','target_index':3},
                    {'after_index':3,'condition':'no_contact','terminal':'__stopped__'}],
        'policies':{'restart':False},'parameters':[]}
    value['steps'] = list(reversed(preparations)) + value['steps']
    report = evaluate(Scenario.model_validate(data),ProgressDraft.model_validate(value),reference)
    assert report['equivalence_verified']
    assert not report['exact_order_match']


def test_invalid_cycle_is_a_reviewable_failure_even_with_full_reference():
    value = draft().model_dump()
    value['branches'][1]['target'] = 'observe'
    reference = {'operations':[{'id':s.operation,'arguments':s.arguments} for s in draft().steps],
                 'branches':[],'policies':{'restart':False},'parameters':[]}
    report = evaluate(scenario(),ProgressDraft.model_validate(value),reference)
    assert not report['contract_valid']
    assert not report['passed']
    assert 'cyclic or backward branch' in report['contract_errors']


def test_bounded_source_contract_repair_never_receives_private_reference(tmp_path):
    store = TeachingStore(tmp_path)
    session = store.create(scenario(), reference={'policies':{'restart':False},'marker':'PRIVATE_ANSWER'})
    prompts = []
    async def model(prompt):
        prompts.append(prompt)
        value = draft().model_dump()
        if len(prompts) == 1: value['branches'][1]['target'] = 'observe'
        return value, {'model':'fixture','elapsed_s':1,'fallback_used':False}
    result = asyncio.run(store.generate(session['id'],1,model))
    assert len(prompts) == 2
    assert 'cyclic or backward branch' in prompts[1]['user']
    assert 'PRIVATE_ANSWER' not in json.dumps(prompts)
    assert result['model']['source_review_used']
    assert result['model']['elapsed_s'] == 2
    assert result['evaluation']['contract_valid']
    assert (tmp_path/session['id']/(result['id']+'.round-1.raw.json')).exists()


def test_saved_attempt_becomes_stale_after_later_coaching(tmp_path):
    store = TeachingStore(tmp_path)
    session = store.create(scenario())
    async def generate(prompt): return draft().model_dump(), {'model': 'fixture'}
    result = asyncio.run(store.generate(session['id'], 1, generate))
    store.coach(session['id'], 1, {'id': 'c3', 'text': 'New coaching'})
    assert store.result(session['id'], result['id'])['stale'] is True


def test_composition_emits_disabled_real_flow_without_changing_bindings():
    bindings = [
        {'operation': 'monitor', 'arguments': {}, 'block_id': 'qm100t_monitor', 'skill_id': 'monitor', 'version': '1.0.0'},
        {'operation': 'return', 'arguments': {'preset': 2}, 'block_id': 'qm100t_return_2', 'skill_id': 'return2', 'version': '1.0.0'},
    ]
    d = draft().model_dump(); d['branches'][0]['target'] = '__blocked__'
    before = deepcopy(bindings)
    result = compose_flow(ProgressDraft.model_validate(d), 'utm_6db4e847e56c439a', bindings)
    assert result['enabled'] is False
    assert [b['id'] for b in result['blocks']] == ['qm100t_monitor', 'qm100t_return_2']
    assert result['blocks'][1]['branches'][0]['target'] == '__stopped__'
    assert bindings == before
    with pytest.raises(ValueError, match='binding'):
        compose_flow(draft(), 'utm_6db4e847e56c439a', bindings[:1])


def test_repeated_operation_composes_unique_block_ids_and_correct_branch_targets():
    d = draft().model_dump()
    repeated = deepcopy(d['steps'][0]); repeated['id'] = 'observe_again'
    d['steps'].insert(1, repeated)
    d['branches'][0]['target'] = 'observe_again'
    bindings = [
        {'operation':'monitor','arguments':{},'block_id':'observe','skill_id':'monitor','version':'1.0.0'},
        {'operation':'return','arguments':{'preset':2},'block_id':'clear','skill_id':'return','version':'1.0.0'}]
    flow = compose_flow(ProgressDraft.model_validate(d), 'utm_6db4e847e56c439a', bindings)
    ids = [b['id'] for b in flow['blocks']]
    assert len(set(ids)) == 3
    assert flow['blocks'][0]['branches'][0]['target'] == ids[1]
    assert flow['blocks'][0]['skill'] == flow['blocks'][1]['skill']

def test_prompt_uses_short_source_aliases_without_changing_evidence_or_history():
    source = scenario()
    original = source.model_dump()
    prompt = build_prompt(source)
    user = json.loads(prompt['user'])
    assert prompt['output_schema'] == user['output_schema']
    assert prompt['evidence_aliases'] == {'e001':'demo'}
    assert user['evidence'][0]['id'] == 'e001'
    assert user['evidence'][0]['content'] == original['evidence'][0]['content']
    assert [c['id'] for c in user['coaching_context']['active_coaching']] == ['c2']
    assert [c['id'] for c in user['coaching_context']['coaching_history']] == ['c1']
    assert source.model_dump() == original


def test_aliases_restore_exact_original_identity_and_do_not_guess_unknown_citations(tmp_path):
    from utils.equipment_skill_teaching import resolve_evidence_aliases
    payload = draft().model_dump()
    payload['steps'][0]['evidence_refs'] = ['e001','invented','c2']
    restored = resolve_evidence_aliases(payload,{'e001':'demo'})
    assert restored['steps'][0]['evidence_refs'] == ['demo','invented','c2']
    assert payload['steps'][0]['evidence_refs'][0] == 'e001'
    assert not evaluate(scenario(),ProgressDraft.model_validate(restored),None)['contract_valid']


def test_alias_ids_avoid_collision_with_original_coaching_ids():
    value = scenario().model_dump()
    value['coaching'].append({'id':'e001','text':'New coaching'})
    prompt=build_prompt(Scenario.model_validate(value))
    assert 'e001' not in prompt['evidence_aliases']
    assert set(prompt['evidence_aliases'].values()) == {'demo'}


def test_model_aliases_are_resolved_before_review_and_final_evaluation(tmp_path):
    store=TeachingStore(tmp_path)
    session=store.create(scenario(),reference={'policies':{'restart':False}})
    calls=[]
    async def model(prompt):
        calls.append(prompt)
        value=draft().model_dump()
        value['steps'][0]['evidence_refs']=['e001']
        return value,{'model':'fixture'}
    result=asyncio.run(store.generate(session['id'],1,model))
    assert len(calls)==1
    assert result['evaluation']['contract_valid']
    assert result['draft']['steps'][0]['evidence_refs']==['demo']


@pytest.mark.parametrize('field,bad_value',[('steps',None),('branches',None),('policies',[])])
def test_malformed_model_containers_reach_bounded_repair(tmp_path,field,bad_value):
    store=TeachingStore(tmp_path);session=store.create(scenario());calls=[]
    async def model(prompt):
        calls.append(prompt);value=draft().model_dump()
        if len(calls)==1:value[field]=bad_value
        return value,{'model':'fixture'}
    result=asyncio.run(store.generate(session['id'],1,model))
    assert len(calls)==2
    assert result['evaluation']['contract_valid']


def test_review_cannot_silently_change_model(tmp_path):
    store=TeachingStore(tmp_path);session=store.create(scenario());calls=[]
    async def model(prompt):
        calls.append(prompt);value=draft().model_dump()
        if len(calls)==1:value['steps']=None
        return value,{'model':'requested' if len(calls)==1 else 'other'}
    with pytest.raises(RuntimeError,match='changed during source review'):
        asyncio.run(store.generate(session['id'],1,model))


def state_scenario():
    value=scenario().model_dump()
    value['initial_state']={'test_started':False,'selected_preset':3,'position':3}
    value['operations'][0]['requires']={'test_started':True}
    value['operations'][1]['requires']={'selected_preset':{'$argument':'preset'}}
    value['operations'][1]['effects']={'position':{'$argument':'preset'}}
    value['operations'].extend([
        {'id':'start','description':'Start the test','effects':{'test_started':True}},
        {'id':'select','description':'Select a preset','arguments':{'preset':'integer'},
         'effects':{'selected_preset':{'$argument':'preset'}}}])
    value['outcomes']=[{'condition':'normal','terminal':'__complete__','requires':{'position':2}},
                       {'condition':'no_contact','terminal':'__stopped__','requires':{'position':2}}]
    return Scenario.model_validate(value)


def state_draft():
    value=draft().model_dump()
    value['steps'].insert(0,{'id':'start','title':'Start','operation':'start','arguments':{},'evidence_refs':['demo']})
    value['steps'].insert(2,{'id':'select','title':'Select','operation':'select','arguments':{'preset':2},'evidence_refs':['demo']})
    value['branches'][0]['target']='select'
    return ProgressDraft.model_validate(value)


def test_source_state_contracts_find_missing_start_and_selector_without_a_reference():
    report=evaluate(state_scenario(),draft(),None)
    assert not report['contract_valid']
    assert any('test_started' in e for e in report['contract_errors'])
    assert any('selected_preset' in e for e in report['contract_errors'])
    assert evaluate(state_scenario(),state_draft(),None)['contract_valid']


def test_source_outcome_requires_explicit_no_result_terminal():
    value=state_draft().model_dump();value['branches'].pop()
    report=evaluate(state_scenario(),ProgressDraft.model_validate(value),None)
    assert any('terminal' in e and 'no_contact' in e for e in report['contract_errors'])


def test_source_state_violations_drive_bounded_review_without_reference_feedback(tmp_path):
    store=TeachingStore(tmp_path);session=store.create(state_scenario(),reference={'marker':'PRIVATE_GOLD'})
    prompts=[]
    async def model(prompt):
        prompts.append(prompt)
        return (draft() if len(prompts)==1 else state_draft()).model_dump(),{'model':'fixture'}
    result=asyncio.run(store.generate(session['id'],1,model))
    assert len(prompts)==2
    assert 'test_started' in prompts[1]['user']
    assert prompts[1]['source_user'] == prompts[0]['user']
    assert prompts[1]['review']['previous_draft'] == draft().model_dump()
    assert 'PRIVATE_GOLD' not in json.dumps(prompts)
    assert result['evaluation']['contract_valid']


def test_changing_range_invalidates_an_earlier_zero():
    source=Scenario.model_validate({'title':'Range and Zero','profile_id':'demo',
        'evidence':[{'id':'demo','kind':'capability','content':'Set range, then zero before starting.'}],
        'operations':[{'id':'range','description':'Set range','effects':{'zeroed':False}},
                      {'id':'zero','description':'Zero','effects':{'zeroed':True}},
                      {'id':'start','description':'Start','requires':{'zeroed':True}}]})
    value={'steps':[{'id':key,'title':key,'operation':key,'evidence_refs':['demo']} for key in ['zero','range','start']]}
    assert not evaluate(source,ProgressDraft.model_validate(value),None)['contract_valid']
    value['steps'][0],value['steps'][1]=value['steps'][1],value['steps'][0]
    assert evaluate(source,ProgressDraft.model_validate(value),None)['contract_valid']


def qm_source_contract_fixture():
    from device_bridges.lab_equipment.modules.qm100t_teaching import authoring_contract
    contract = authoring_contract()
    source = {'title': 'Primitive state fixture', 'profile_id': 'qm-test',
              'evidence': [{'id': 'primitive', 'kind': 'capability', 'content': 'Primitive contracts.'}],
              'operations': [], **{key: value for key, value in contract.items() if key != 'operations'}}
    for key, facts in contract['operations'].items():
        source['operations'].append({'id': key, 'description': key, **facts,
            'arguments': {'preset': 'integer'} if key in ('select_return', 'return') else {}})
    sequence = [('configure_specimen', {}), ('select_return', {'preset': 3}),
                ('return', {'preset': 3}), ('verify_start', {}), ('configure_speed_range', {}),
                ('zero', {}), ('start', {}), ('monitor', {}), ('await_auto_return', {}),
                ('select_return', {'preset': 2}), ('return', {'preset': 2}),
                ('collect_csv', {}), ('next_test', {})]
    value = {'steps': [{'id': f's{i}', 'title': op, 'operation': op, 'arguments': args,
                       'evidence_refs': ['primitive']} for i, (op, args) in enumerate(sequence)],
             'branches': [{'after': 's7', 'condition': 'no_contact', 'target': 's9', 'evidence_refs': ['primitive']},
                          {'after': 's10', 'condition': 'no_contact', 'target': '__stopped__', 'evidence_refs': ['primitive']}]}
    return Scenario.model_validate(source), value


def test_contact_branch_cannot_skip_contact_observation():
    source, value = qm_source_contract_fixture()
    assert evaluate(source, ProgressDraft.model_validate(value), None)['contract_valid']
    value['branches'][0]['after'] = 's3'
    report = evaluate(source, ProgressDraft.model_validate(value), None)
    assert not report['contract_valid']
    assert any('condition' in error and 'test_terminated' in error for error in report['contract_errors'])


def test_moving_after_ready_cannot_start_at_clearance():
    source, value = qm_source_contract_fixture()
    extra = deepcopy(value['steps'][9:11])
    for step in extra: step['id'] += '_early'
    value['steps'][6:6] = extra
    report = evaluate(source, ProgressDraft.model_validate(value), None)
    assert not report['contract_valid']
    assert any('(start)' in error and ('position_preset' in error or 'start_ready' in error)
               for error in report['contract_errors'])


def test_single_trial_cannot_fall_through_into_an_extra_return_after_next_test():
    source, value = qm_source_contract_fixture()
    extra = deepcopy(value['steps'][9:11])
    for step in extra: step['id'] += '_extra'
    value['steps'].extend(extra)
    value['branches'][0]['target'] = 's9_extra'
    value['branches'][1]['after'] = 's10_extra'
    report = evaluate(source, ProgressDraft.model_validate(value), None)
    assert not report['contract_valid']
    assert any('normal:' in error and 'next_test_prepared' in error for error in report['contract_errors'])


def test_pre_test_zero_cannot_precede_return_to_test_position():
    source, value = qm_source_contract_fixture()
    zero = value['steps'].pop(5)
    speed = value['steps'].pop(4)
    value['steps'].insert(1, speed)
    value['steps'].insert(2, zero)
    report = evaluate(source, ProgressDraft.model_validate(value), None)
    assert not report['contract_valid']
    assert any('zeroed' in error or '(zero)' in error for error in report['contract_errors'])
