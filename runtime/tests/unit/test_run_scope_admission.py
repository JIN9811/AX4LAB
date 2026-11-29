"""A review reference cannot be silently discarded by the ordinary run API."""
import httpx
import pytest


@pytest.mark.asyncio
@pytest.mark.usefixtures('handoff_no_external')
@pytest.mark.parametrize('endpoint',['/api/run/start','/api/runtime/start','/api/graphs/atr_closed_loop/run'])
async def test_unimplemented_review_scope_cannot_start_a_different_registered_program(monkeypatch,endpoint):
    from app import main
    attempts=[]
    async def recorded_start(**payload):
        attempts.append(payload)
        return {'ok':True,'status':'recorded_controller_boundary'}
    monkeypatch.setattr(main.controller,'start',recorded_start)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://recorded') as client:
        rejected=await client.post(endpoint,json={'mode':'test','route_review':'a'*64,'session_id':'synthetic-session'})
        assert rejected.status_code==422,rejected.text[:300]
        assert not attempts
        errors=rejected.json()['detail']
        assert {e['loc'][-1] for e in errors}=={'route_review','session_id'}
        accepted=await client.post(endpoint,json={'mode':'test','goal':'Recorded legacy API boundary'})
        assert accepted.status_code==200 and accepted.json()['ok']
        assert len(attempts)==1 and attempts[0]['goal']=='Recorded legacy API boundary'
