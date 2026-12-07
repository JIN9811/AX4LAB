import asyncio
import json

import httpx
import pytest

from utils.equipment_teaching_model import generate_with_target, model_matches


@pytest.mark.parametrize('actual,expected_result', [('gpt-5.5',True),('gpt-5.5-2026-04-23',True),
    ('gpt-5.5-mini',False),('gpt-5.5-pro',False),('gpt-5.5-2026-04-23-extra',False)])
def test_model_identity_requires_exact_model_or_dated_snapshot(actual,expected_result):
    assert model_matches('gpt-5.5',actual) is expected_result


def test_ollama_receives_full_context_explicitly_and_no_hardware_tools(monkeypatch):
    original = httpx.AsyncClient
    def respond(request):
        data = json.loads(request.content)
        assert request.url.path == '/api/chat'
        assert data['options']['num_ctx'] == 65536
        assert data['stream'] is True
        assert data['think'] is False
        assert data['messages'][1]['content'] == 'source evidence'
        assert 'tools' not in data
        chunks = [{'model':'gemma4:31b','message':{'content':'{"steps":'}},
                  {'model':'gemma4:31b','done':True,'done_reason':'stop',
                   'message':{'content':' []}'},'prompt_eval_count':200,'eval_count':20}]
        return httpx.Response(200,text='\n'.join(json.dumps(c) for c in chunks))
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    result,meta=asyncio.run(generate_with_target({'id':'local','model':'gemma4:31b','provider':'vllm',
        'base_url':'http://localhost:11434/v1','protocol':'ollama','context_tokens':65536},
        {'system':'instructions','user':'source evidence'}))
    assert result == {'steps': []}
    assert meta['model'] == 'gemma4:31b'
    assert meta['fallback_used'] is False


def test_ollama_source_review_uses_separate_assistant_and_correction_turns(monkeypatch):
    original = httpx.AsyncClient
    previous = {'steps': [], 'branches': []}
    def respond(request):
        data = json.loads(request.content)
        assert [message['role'] for message in data['messages']] == ['system', 'user', 'assistant', 'user']
        assert data['messages'][1]['content'] == 'source only'
        assert json.loads(data['messages'][2]['content']) == previous
        feedback = json.loads(data['messages'][3]['content'])
        assert feedback['issues'] == ['Missing required terminal']
        assert 'previous_draft' not in feedback
        assert 'tools' not in data
        return httpx.Response(200, text=json.dumps({'model':'gemma4:31b','done':True,
            'done_reason':'stop','message':{'content':'{"steps": []}'}}))
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    result, _ = asyncio.run(generate_with_target({'id':'local','model':'gemma4:31b','provider':'vllm',
        'base_url':'http://localhost:11434/v1','protocol':'ollama','context_tokens':65536},
        {'system':'instructions','user':'flattened source and correction','source_user':'source only',
         'review':{'previous_draft':previous,'issues':['Missing required terminal'],
                   'instruction':'Return the corrected complete draft.'}}))
    assert result == {'steps': []}


def test_ollama_enforces_the_same_schema_supplied_in_the_authoring_prompt(monkeypatch):
    original = httpx.AsyncClient
    schema = {'type':'object','additionalProperties':False,'properties':{'steps':{'type':'array'}},'required':['steps']}
    def respond(request):
        data = json.loads(request.content)
        assert data['format'] == schema
        return httpx.Response(200,text=json.dumps({'model':'gemma4:31b','done':True,
            'done_reason':'stop','message':{'content':'{"steps": []}'}}))
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs: original(transport=httpx.MockTransport(respond)))
    _, meta = asyncio.run(generate_with_target({'id':'local','model':'gemma4:31b','provider':'vllm',
        'base_url':'http://localhost:11434/v1','protocol':'ollama','context_tokens':65536},
        {'system':'instructions','user':'source evidence','output_schema':schema}))
    assert meta['generation_settings']['structured_output'] is True
