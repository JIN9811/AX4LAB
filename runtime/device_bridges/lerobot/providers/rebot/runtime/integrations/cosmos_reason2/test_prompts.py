import json
import pytest
from integrations.cosmos_reason2 import engine


def test_prompt_uses_observed_camera_and_preserves_custom_question(tmp_path):
    build = getattr(engine, 'build_prompt', None)
    assert build is not None, 'shared structured prompt is missing'
    (tmp_path/'observation.json').write_text(json.dumps({'camera':'right_wrist','target':'physical'}))
    p=build(tmp_path/'input.png','Check the specimen near the printer.')
    assert p['system']=='You are a helpful assistant.'
    assert p['camera']=='right_wrist'
    assert 'foreground' in p['user'] and 'another' in p['user']
    assert 'Check the specimen near the printer.' in p['user']
    assert p['version']
    assert '<think>' not in p['user']


def test_reasoning_is_explicit_and_no_camera_label_is_invented(tmp_path):
    build = getattr(engine, 'build_prompt', None)
    assert build is not None, 'shared structured prompt is missing'
    p=build(tmp_path/'input.png',reasoning=True)
    assert p['camera']=='unknown'
    assert 'uncertain' in p['user'] and '<think>' in p['user']
    assert p['sampling']['temperature']==0.6
    assert p['sampling']['top_p']==0.95


def test_default_prompt_requests_only_state_and_bounds_generation(tmp_path):
    p = engine.build_prompt(tmp_path/'input.png')
    assert p['response_mode'] == 'state'
    assert p['max_output_tokens'] == 32
    assert '"state"' in p['user']
    assert 'Write evidence first' not in p['user']
    assert 'Do not output explanations' in p['user']
    detailed = engine.build_prompt(tmp_path/'input.png', reasoning=True)
    assert detailed['response_mode'] == 'detailed'


def test_state_only_response_is_exact_and_never_guesses_malformed_answers():
    from integrations.cosmos_reason2.prompts import parse_structured_answer
    assert parse_structured_answer('{"state":"uncertain"}', state_only=True) == {'state':'uncertain'}
    for text in ['{"state":"held","evidence":[]}', '{"state":"success"}',
                 '{"state":"held"} extra', '<think>unfinished', 'held']:
        with pytest.raises(ValueError):
            parse_structured_answer(text, state_only=True)


def test_empty_evidence_is_not_a_structured_observation():
    validate=getattr(engine,'validate_assessment',None)
    assert validate is not None, 'structured assessment validator is missing'
    with pytest.raises(ValueError):
        validate({'state':'held','evidence':[],'limitations':[]})
    assert validate({'state':'uncertain','evidence':['Gripping gap is out of view.'],'limitations':[]})['state']=='uncertain'


@pytest.mark.parametrize('text', [
    '{"state":"held","evidence":["object"]}',
    '{"state":"held","evidence":["object"],"limitations":[]} contradictory tail',
    '{"state":"held","evidence":["object"],"limitations":[],"command":"move"}',
])
def test_structured_reply_must_be_one_complete_schema_object(text):
    from integrations.cosmos_reason2 import prompts
    parse=getattr(prompts,'parse_structured_answer',None)
    assert parse is not None
    with pytest.raises(ValueError):parse(text)
