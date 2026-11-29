import json
from types import SimpleNamespace
import pytest
from agents.core.orchestrator.behavior_contract import intent_request,admit_interpretation,GroundingError
from agents.core.orchestrator.agent import OrchestratorAgent
from backends.llm_backend import LLMResponse


def scope():
    return {'source_policy':'operator_and_current_capabilities','roles':{'entry':'idle','guard':'guardian','success':'complete','failure':'error'},
            'planning_brief':{'initial_request':'If the image is unclear, inspect again. If compression is unknown, ask for review.'},
            'capabilities':{'vision':{'predicates':['next_stage:vision','next_stage:guardian']},
                            'equipment':{'predicates':[]},'bo':{'predicates':[]}},'studies':{}}


def response(source='vision',signal='no_report',target='vision'):
    text='If the image is unclear, inspect again.'
    row={'quote':text,'condition_quote':'the image is unclear','action_quote':'inspect again',
         'source':source,'observed':signal,'expected':target}
    body={'kind':'examples','examples':[row],'explanation':'An unclear view requires a reported reinspection request.'}
    return LLMResponse(text=json.dumps(body),model='recorded',raw={'ax4lab_delivery':{'provider':'vllm','endpoint':'fixture','model':'recorded'}})


@pytest.mark.parametrize('source,target',[('vision','vision'),('bo','complete')])
def test_absent_report_cannot_be_interpreted_as_retry_or_success(source,target):
    packet,_=intent_request(scope()['planning_brief']['initial_request'],scope(),[])
    with pytest.raises(GroundingError,match='Absent|absent|Missing|missing'):
        admit_interpretation(response(source=source,target=target),packet)


@pytest.mark.parametrize('target',['guardian','error'])
def test_absent_report_can_only_request_review_or_failure(target):
    packet,_=intent_request(scope()['planning_brief']['initial_request'],scope(),[])
    assert admit_interpretation(response(target=target),packet)['examples'][0]['signals']==[]


@pytest.mark.asyncio
async def test_actual_agent_reinterprets_missing_signal_then_preserves_reported_retry():
    calls=[]
    async def complete(*args,**kwargs):
        packet=json.loads(args[1]);calls.append(packet)
        return response(signal='no_report' if len(calls)==1 else 'next_stage:vision')
    result=await OrchestratorAgent().interpret_experiment_behavior(SimpleNamespace(complete=complete),
        request=scope()['planning_brief']['initial_request'],inputs=scope(),retained=[],timeout_s=20)
    assert len(calls)==2 and 'grounding_correction' in calls[1]
    assert result['examples'][0]['signals']==['next_stage:vision']
    assert result['examples'][0]['expected']=='vision'


def test_old_missing_report_expectation_cannot_survive_as_retained_authority():
    retained=[{'source':'bo','signals':[],'expected':'complete','quote':'Old retained requirement'}]
    packet,_=intent_request(scope()['planning_brief']['initial_request'],scope(),retained)
    with pytest.raises(GroundingError,match='Absent'):
        admit_interpretation(response(signal='next_stage:vision'),packet)
