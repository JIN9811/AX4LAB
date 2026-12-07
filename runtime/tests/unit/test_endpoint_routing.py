"""Endpoint identity, not served model names, determines I/O and lifecycle."""
import json
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from backends.vllm_client import VLLMBackend
from backends.openai_client import OpenAIBackend
from backends.model_router import ModelRouter


@pytest.mark.asyncio
async def test_cold_load_uses_startup_budget_not_inference_timeout(monkeypatch):
    class Runtime:
        startup_timeout_s = 0.2
        async def load_model(self, target):
            return {'enabled': True, 'loaded': True}
        async def base_url_for_model(self, target):
            return 'http://managed.test:31001/v1'
    backend = VLLMBackend(nemoclaw_runtime=Runtime(), timeout_s=0.01)
    backend._endpoint_routes = routes()
    backend._endpoint_routes['first']['management_id'] = 'deployment-main'
    original = httpx.AsyncClient
    async def respond(request):
        await asyncio.sleep(0.03)
        return httpx.Response(200, json={'data': [{'id': 'same-model'}]})
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    assert (await backend.load_model('endpoint:first'))['loaded']


def routes():
    return {
        'first': dict(id='first', provider='vllm', base_url='http://first.test/v1',
                      model='same-model', access_token='first-secret', management_id='',
                      capabilities={'text': True, 'vision': True}),
        'second': dict(id='second', provider='vllm', base_url='http://second.test/v1',
                       model='same-model', access_token='second-secret', management_id='',
                       capabilities={'text': True, 'vision': False}),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['vllm', 'openai'])
async def test_same_served_model_on_two_endpoints_keeps_url_and_token_identity(monkeypatch, kind):
    seen = []
    async def respond(request):
        seen.append((str(request.url), request.headers.get('Authorization'), json.loads(request.content)['model']))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'OK'}}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    backend = (VLLMBackend if kind == 'vllm' else OpenAIBackend)(base_url='http://wrong.test/v1', api_key='wrong-secret')
    backend._endpoint_routes = {key: {**row, 'provider': kind} for key, row in routes().items()}
    for key in ('first', 'second'):
        await backend.complete(model=f'endpoint:{key}', system_prompt='s', user_prompt='u')
    assert seen == [('http://first.test/v1/chat/completions', 'Bearer first-secret', 'same-model'),
                    ('http://second.test/v1/chat/completions', 'Bearer second-secret', 'same-model')]


@pytest.mark.asyncio
async def test_missing_or_ambiguous_endpoint_never_uses_default_server():
    backend = VLLMBackend(base_url='http://wrong.test/v1')
    backend._endpoint_routes = routes()
    for ref in ('endpoint:removed', 'same-model', 'unregistered'):
        with pytest.raises(ValueError):
            await backend._base_url_for_model(ref)


@pytest.mark.asyncio
async def test_lifecycle_uses_management_target_not_model_name(monkeypatch):
    calls = []
    class Runtime:
        async def base_url_for_model(self, target):
            assert target == 'deployment-main'
            return 'http://managed.test:31001/v1'
        async def load_model(self, target):
            calls.append(('load', target))
            return {'enabled': True, 'loaded': True}
        async def unload_model(self, target):
            calls.append(('unload', target))
            return {'enabled': True, 'unloaded': True}
    backend = VLLMBackend(nemoclaw_runtime=Runtime())
    backend._endpoint_routes = routes()
    backend._endpoint_routes['first']['management_id'] = 'deployment-main'
    original = httpx.AsyncClient
    async def respond(request):
        assert str(request.url) == 'http://managed.test:31001/v1/models'
        assert request.headers['Authorization'] == 'Bearer first-secret'
        return httpx.Response(200, json={'data': [{'id': 'same-model'}]})
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    await backend.load_model('endpoint:first')
    await backend.unload_model('endpoint:first')
    assert calls == [('load', 'deployment-main'), ('unload', 'deployment-main')]
    with pytest.raises(ValueError):
        await backend.load_model('endpoint:second')


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['offline', 'wrong-model', 'rejected'])
async def test_managed_load_requires_live_served_model_not_stale_deployment(monkeypatch, failure):
    class Runtime:
        async def load_model(self, target):
            return {'enabled': True, 'loaded': failure != 'rejected'}
        async def base_url_for_model(self, target):
            return 'http://managed.test:31001/v1'
    backend = VLLMBackend(nemoclaw_runtime=Runtime(), timeout_s=0.01)
    backend._endpoint_routes = routes()
    backend._endpoint_routes['first']['management_id'] = 'deployment-main'
    original = httpx.AsyncClient
    async def respond(request):
        if failure == 'offline':
            raise httpx.ConnectError('not listening yet', request=request)
        return httpx.Response(200, json={'data': [{'id': 'unrelated-model'}]})
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    with pytest.raises(RuntimeError, match='not ready'):
        await backend.load_model('endpoint:first')


def test_worker_default_is_generic_and_missing_role_does_not_invent_a_model():
    router = ModelRouter({'models': {'worker': {'primary': 'endpoint:local'}}})
    assert router.select('vision_observation').primary == 'endpoint:local'
    assert router.select('vision_observation').role == 'worker'
    with pytest.raises(ValueError):
        ModelRouter({'models': {}}).select('vision_observation')


def test_old_role_key_is_normalized_only_on_import():
    router = ModelRouter({'models': {'e4b': {'primary': 'endpoint:local'}},
                          'task_routes': {'design_reasoning': 'e4b'}})
    assert router.select('design_reasoning').role == 'worker'
    assert router.select('vision_observation').primary == 'endpoint:local'
