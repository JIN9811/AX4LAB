from copy import deepcopy
import json
import pytest
from app.inverse_route import _inspect_attempt
from app.inverse_authoring import _metric_contracts
from agents.core.orchestrator.experiment_route import ExperimentRouteProposal, amendment_operations
from agents.core.orchestrator.route_amendment import amendment_request, AmendmentResponse, apply_amendment
from backends.llm_backend import LLMResponse
from orchestrator.approval_binding import fingerprint
from tests.unit.test_measured import example


def case():
    original, scope, _, response, _, _ = example('en')
    scope.update(metric_protocols={'loss':{'method':'loading_work.v1','unit':'J/g',
                       'requires':['curve','mass'],'requires_objective_parameters':True}},
                 knowledge_evidence={'sources':[]}, equipment={'devices':[]}, evidence_bindings={})
    plan=original.candidate.model_dump(exclude_none=True)
    plan['protocol']['endpoints']=[{'stage':'measure','metric':'loss','unit':'J/g'}]
    plan['steps'][1]['operation']='sample'
    text='Choose the next geometry only after a valid new measurement.'
    initial=ExperimentRouteProposal.from_reply('original', response(plan),inputs=scope,
        author_scope_digest=fingerprint({'request':text,'inputs':scope}))
    return initial,scope,response,text


def test_registered_measurement_requirements_reach_the_author_without_invented_values():
    registry={'metric_protocols':{'work':{'method':'loading_work.v1','unit':'J/g','requires':['mass','curve'],
                                        'requires_objective_parameters':True}}}
    contracts, _ = _metric_contracts(registry)
    assert contracts['work']['requires_objective_parameters'] is True
    assert 'parameters' not in contracts['work']


def test_missing_measurement_method_is_repairable_in_the_same_author_transaction():
    original,scope,response,text=case()
    _,_,findings,_ = _inspect_attempt(original.candidate,scope)
    errors=[f for f in findings if f['code']=='measurement_method_unresolved']
    assert len(errors)==1 and 'loading_work.v1' in errors[0]['detail']
    packet,_=amendment_request(text,scope,original,errors)
    assert 'replace_endpoint' in {r['properties']['op']['const'] for r in amendment_operations(packet['response_schema'])}
    endpoint=original.candidate.protocol.endpoints[0].model_dump(exclude_none=True)
    endpoint['method']='loading_work.v1'
    reply=response({'kind':'amend','changes':[{'op':'replace_endpoint','index':0,'value':endpoint}]})
    corrected=apply_amendment(original,scope,AmendmentResponse.from_reply(packet,reply))
    _,_,after,_=_inspect_attempt(corrected,scope)
    assert not [f for f in after if f['code']=='measurement_method_unresolved']
    assert corrected.protocol.endpoints[0].method=='loading_work.v1'
    assert corrected.protocol.replicates == original.candidate.protocol.replicates


@pytest.mark.parametrize('method,unit',[('wrong.v1','J/g'),('loading_work.v1','MPa')])
def test_incompatible_method_or_unit_stays_held(method,unit):
    original,scope,_,_=case()
    plan=original.candidate.model_dump(exclude_none=True)
    plan['protocol']['endpoints'][0].update(method=method,unit=unit)
    from agents.core.orchestrator.experiment_route import InferredRoute
    _,_,findings,_=_inspect_attempt(InferredRoute.model_validate(plan),scope)
    assert 'measurement_method_unresolved' in {f['code'] for f in findings}


def test_legacy_optional_method_and_unregistered_owner_output_are_not_reinterpreted():
    original,scope,_,_=case()
    scope['metric_protocols']['loss']['requires_objective_parameters']=False
    _,_,findings,_=_inspect_attempt(original.candidate,scope)
    assert 'measurement_method_unresolved' not in {f['code'] for f in findings}
    scope['metric_protocols']={}
    _,_,findings,_=_inspect_attempt(original.candidate,scope)
    assert 'measurement_method_unresolved' not in {f['code'] for f in findings}
