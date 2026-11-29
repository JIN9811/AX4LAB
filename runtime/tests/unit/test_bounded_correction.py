from copy import deepcopy
import json
import pytest
from agents.core.orchestrator.experiment_route import guided_author_prompt, InverseRouteResponseSchema
from tests.unit.test_itinerary_repair import conflict


def expand(table):
    return [dict(zip(group['columns'], row, strict=True))
            for group in table['record_groups'] for row in group['rows']]


def test_atomic_correction_is_lossless_and_keeps_canonical_seal():
    _, _, packet, _, body = conflict()
    packet['rejected_amendment'] = {'response': body, 'findings': ['unresolved flow'], 'packet_digest': 'retained'}
    before = deepcopy(packet)
    wire = json.loads(guided_author_prompt(json.dumps(packet), InverseRouteResponseSchema(packet['response_schema'])))
    assert packet == before
    from orchestrator.approval_binding import fingerprint
    assert wire['base'] == {'binding_sha256': fingerprint(packet['base'])}
    restored = deepcopy(wire['inputs'])
    for cap in restored['capabilities'].values():
        if 'predicate_sets' in cap:
            cap['predicates'] = [v for ref in cap.pop('predicate_sets') for v in wire['predicate_sets'][ref]]
    assert restored == packet['inputs']
    assert wire['findings'] == packet['findings']
    assert wire['proposal']['protocol'] == packet['proposal']['protocol']
    assert expand(wire['proposal']['steps']) == packet['proposal']['steps']
    assert expand(wire['proposal']['graph_edit']['actions']) == packet['proposal']['graph_edit']['actions']
    changed = wire['rejected_amendment']['response']['changes'][0]['value']
    assert expand(changed['steps']) == body['changes'][0]['value']['steps']
    assert changed['outbound'] == body['changes'][0]['value']['outbound']
    assert 'record_groups' in wire['instruction']
    assert wire['allowed_edits']['replace_execution_plan']


@pytest.mark.parametrize('field,value', [('extra',None),('purpose','不同한 설명'),('operation',None)])
def test_record_tables_keep_null_absent_unicode_and_order(field,value):
    _, _, packet, _, body = conflict()
    packet['proposal']['steps'][0][field] = value
    packet['rejected_amendment'] = {'response': body}
    wire = json.loads(guided_author_prompt(json.dumps(packet), InverseRouteResponseSchema(packet['response_schema'])))
    assert expand(wire['proposal']['steps']) == packet['proposal']['steps']


def test_initial_atomic_repair_keeps_existing_prompt_contract():
    _, _, packet, _, _ = conflict()
    wire = json.loads(guided_author_prompt(json.dumps(packet), InverseRouteResponseSchema(packet['response_schema'])))
    assert wire['proposal']['steps'] == {str(i): row for i,row in enumerate(packet['proposal']['steps'])}
    assert 'record_groups' not in wire['instruction']


def test_shared_predicate_vocabulary_does_not_widen_an_owner():
    _, _, packet, _, body = conflict()
    caps = packet['inputs']['capabilities']
    owners = list(caps)[:3]
    for owner,values in zip(owners,[['next_stage:one','next_stage:two','decision:stop'],
                                   ['decision:stop','next_stage:one','next_stage:two'],
                                   ['next_stage:one']]):
        caps[owner]['predicates'] = values
    packet['rejected_amendment'] = {'response':body}
    wire = json.loads(guided_author_prompt(json.dumps(packet), InverseRouteResponseSchema(packet['response_schema'])))
    projected = wire['inputs']['capabilities']
    for owner in owners:
        actual = [v for ref in projected[owner]['predicate_sets'] for v in wire['predicate_sets'][ref]]
        assert actual == caps[owner]['predicates']
