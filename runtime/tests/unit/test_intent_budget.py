from copy import deepcopy
import json

import sys
sys.path.append("/usr/lib/python3/dist-packages")
import jsonschema
import pytest

from agents.core.orchestrator.behavior_contract import intent_request, api_behavior_format
from agents.core.orchestrator.experiment_route import guided_author_prompt
from tests.unit.test_missing_report_intent import scope, response
from tests.unit.test_itinerary_repair import conflict


@pytest.mark.parametrize('provider', ['vllm', 'openai'])
@pytest.mark.parametrize('target', ['vision', 'complete'])
def test_decoder_rejects_missing_report_retry_or_completion(provider, target):
    packet, decoder = intent_request(scope()['planning_brief']['initial_request'], scope(), [])
    body = json.loads(response(target=target).text)
    body['examples'][0]['simultaneous'] = None
    if provider == 'openai':
        body['language'] = 'en'
        schema = api_behavior_format(decoder)['json_schema']['schema']
    else:
        schema = decoder.schema
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(body, schema)


@pytest.mark.parametrize('provider', ['vllm', 'openai'])
@pytest.mark.parametrize('signal,target', [('no_report', 'guardian'), ('no_report', 'error'), ('next_stage:vision', 'vision')])
def test_decoder_retains_reported_retry_and_safe_unknown_dispositions(provider, signal, target):
    _, decoder = intent_request(scope()['planning_brief']['initial_request'], scope(), [])
    body = json.loads(response(signal=signal, target=target).text)
    body['examples'][0]['simultaneous'] = None
    if provider == 'openai':
        body['language'] = 'en'
        schema = api_behavior_format(decoder)['json_schema']['schema']
    else:
        schema = decoder.schema
    jsonschema.validate(body, schema)


def test_atomic_repair_prompt_keeps_scope_without_conflicting_index_instructions():
    _, _, packet, _, _ = conflict()
    from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema
    before = deepcopy(packet)
    wire = json.loads(guided_author_prompt(json.dumps(packet), InverseRouteResponseSchema(packet['response_schema'])))
    assert packet == before
    assert wire['request'] == packet['request'] and wire['inputs'] == packet['inputs']
    assert wire['base'] == packet['base'] and wire['findings'] == packet['findings']
    assert wire['proposal']['protocol'] == packet['proposal']['protocol']
    assert wire['proposal']['design_basis']['handoffs'] == {str(i): v for i, v in enumerate(packet['proposal']['design_basis']['handoffs'])}
    assert 'Work against the original indices' not in wire['instruction']
    assert 'All indices refer to the ORIGINAL arrays' not in wire['instruction']
    assert 'fallback' in wire['instruction'] and 'cases' in wire['instruction']
    assert 'replace_execution_plan' in wire['allowed_edits']


def test_empty_predicate_catalog_still_allows_safe_unknown_and_clarification():
    inputs = scope()
    for owner in inputs['capabilities'].values():
        owner['predicates'] = []
    _, decoder = intent_request('Ask before acting.', inputs, [])
    schema = decoder.schema
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate({'kind': 'clarify', 'language': 'en', 'examples': [], 'explanation': 'Which measurement?'}, schema)
    invalid = json.loads(response().text)
    invalid['examples'][0]['simultaneous'] = None
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid, schema)


@pytest.mark.parametrize('same', [False, True])
def test_guided_prompt_deduplicates_only_identical_operator_text(same):
    from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema
    _, _, packet, _, _ = conflict()
    packet['inputs'].setdefault('planning_brief', {})['initial_request'] = packet['request'] if same else 'Preserve this different initial request.'
    before = deepcopy(packet)
    projected = json.loads(guided_author_prompt(json.dumps(packet), InverseRouteResponseSchema(packet['response_schema'])))
    assert packet == before
    assert projected['request'] == packet['request']
    if same:
        brief = projected['inputs']['planning_brief']
        assert 'initial_request' not in brief and brief.pop('initial_request_ref') == '/request'
        brief['initial_request'] = projected['request']
    assert projected['inputs'] == packet['inputs']
