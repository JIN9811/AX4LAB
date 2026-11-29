from copy import deepcopy
import json
import sys
sys.path.append('/usr/lib/python3/dist-packages')
import jsonschema
import pytest

from agents.core.orchestrator.experiment_route import author_response_schema, ExperimentRouteProposal
from tests.unit.test_measured import example


def field_schema(scope, field):
    schema = author_response_schema(scope).schema
    if field == 'steps':
        return {'$defs':schema['$defs'], **schema['properties']['steps']}
    protocol = schema['$defs']['ExperimentProtocol']['properties']
    return {'$defs':schema['$defs'], **protocol['endpoints']}


@pytest.mark.parametrize('stage', ['idle', 'audit', 'measure'])
def test_registered_operation_is_not_portable_to_a_foreign_stage(stage):
    _, scope, _, _, _, _ = example('en')
    stages = [scope['roles']['entry'], stage] if stage != scope['roles']['entry'] else [stage]
    steps = [{'stage':s, 'operation':'sample' if i == len(stages)-1 else None, 'purpose':'Review'} for i,s in enumerate(stages)]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(steps, field_schema(scope,'steps'))


def test_owner_can_select_its_operation_without_claiming_ready():
    _, scope, _, _, _, _ = example('en')
    steps = [{'stage':scope['roles']['entry'],'operation':None,'purpose':'Scope'},
             {'stage':'tune','operation':'sample','purpose':'Review an initial sample'}]
    jsonschema.validate(steps, field_schema(scope,'steps'))
    assert not scope['capabilities']['tune'].get('availability')


@pytest.mark.parametrize('stage', [None, 'audit', 'tune'])
def test_endpoint_operation_requires_its_owner(stage):
    initial,scope,_,_,_,_=example('en')
    endpoint=initial.candidate.protocol.endpoints[0].model_dump()
    scope['capabilities']['measure']['operations']=['analyze']
    endpoint.update(stage=stage, operation='analyze', method=None)
    owner=next(s for s,c in scope['capabilities'].items() if 'analyze' in c.get('operations',[]))
    assert stage != owner
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate([endpoint], field_schema(scope,'endpoints'))


def test_received_provider_cannot_bypass_owned_operation_schema():
    initial,scope,_,reply,_,_=example('en')
    raw=json.loads(initial.provider_text)
    raw['steps'][0]['operation']='sample'
    with pytest.raises(ValueError,match='operation|Operation'):
        ExperimentRouteProposal.from_reply('receipt',reply(raw),inputs=scope)


def test_legacy_saved_proposal_readability_is_unchanged():
    initial,scope,_,reply,_,_=example('en')
    raw=json.loads(initial.provider_text)
    scope=deepcopy(scope);scope.pop('source_policy')
    raw['graph_edit']=initial.candidate.graph_edit.model_dump(exclude_none=True)
    assert ExperimentRouteProposal.from_reply('legacy',reply(raw),inputs=scope).candidate.steps == initial.candidate.steps
