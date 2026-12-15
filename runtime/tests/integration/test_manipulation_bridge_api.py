"""Manipulation routes relay existing task semantics without duplicate effects."""
import asyncio
import json
import httpx
from fastapi import FastAPI


def test_aliases_preserve_target_revision_and_binary_upload(monkeypatch):
    from device_bridges.lerobot import manipulation_api
    calls = []
    def upstream(request):
        calls.append(request)
        if request.url.path == '/api/session':return httpx.Response(200,json={'token':'local-token'})
        return httpx.Response(200,json={'id':'same-run','revision':7})
    monkeypatch.setattr(manipulation_api, '_client', lambda: httpx.AsyncClient(base_url='http://127.0.0.1:8787',transport=httpx.MockTransport(upstream)))
    app=FastAPI();app.include_router(manipulation_api.router)
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',123)),base_url='http://127.0.0.1:7861') as c:
            response=await c.post('/api/manipulation/runs',json={'task_id':'existing','revision':7,'mode':'planning'},headers={'X-AX4LAB-Target':'isaac'})
            assert response.json()['id']=='same-run'
            assert calls[-1].headers['X-AX4LAB-Target']=='isaac'
            assert json.loads(calls[-1].content)['revision']==7
            await c.post('/api/manipulation/grasp/stls?name=part.stl&scale_to_m=0.001',content=b'stl bytes',headers={'Content-Type':'model/stl'})
            assert calls[-1].content==b'stl bytes'
            assert calls[-1].url.params['name']=='part.stl'
            before=len(calls)
            assert (await c.post('/api/manipulation/arbitrary/command',json={})).status_code==404
            assert len(calls)==before
    asyncio.run(exercise())


def test_uncertain_command_is_not_replayed(monkeypatch, tmp_path):
    from experiments.workcell import Workcell
    from device_bridges.lerobot import task_console
    monkeypatch.setattr(task_console, "_workcell", lambda: Workcell(tmp_path))
    from device_bridges.lerobot import manipulation_api
    calls=[]
    def upstream(request):
        calls.append(request.method)
        if request.url.path=='/api/session':return httpx.Response(200,json={'token':'local-token'})
        raise httpx.ReadTimeout('lost response')
    monkeypatch.setattr(manipulation_api,'_client',lambda:httpx.AsyncClient(base_url='http://127.0.0.1:8787',transport=httpx.MockTransport(upstream)))
    app=FastAPI();app.include_router(manipulation_api.router)
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',123)),base_url='http://127.0.0.1:7861') as c:
            assert (await c.post('/api/manipulation/runs',json={'task_id':'existing','revision':7,'mode':'planning'})).status_code==504
    asyncio.run(exercise());assert calls==['GET','POST']
