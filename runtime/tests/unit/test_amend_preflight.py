import pytest
from tests.unit.test_measured import example
from agents.core.orchestrator.route_amendment import amendment_request
from app.inverse_route import _review_with_author


@pytest.mark.asyncio
async def test_local_decision_schema_conflict_is_not_a_lost_provider_response(monkeypatch):
    from dataclasses import replace
    from orchestrator.approval_binding import fingerprint
    initial,scope,_,_,findings,_=example('en')
    text='Choose the next geometry only after a valid new measurement.'
    scope['behavioral_intent']={'kind':'examples','examples':[{'source':'tune','signals':[],'expected':'end'}]}
    initial=replace(initial,author_scope_digest=fingerprint({'request':text,'inputs':scope}))
    monkeypatch.setattr('app.inverse_route._review_attempt',lambda *a:(None,[],findings))
    attempts=[]
    async def propose(*a,**kw):return initial
    async def amend(*a,**kw):
        amendment_request(text,scope,initial,findings)
        attempts.append('provider transport')
        raise AssertionError('An invalid schema reached a provider')
    *_,trace=await _review_with_author(propose,amend,None,text,scope,None,None,20,lambda:None)
    assert not attempts
    assert trace['amendment_outcome']=='blocked_before_request'
    assert trace['findings'][-1]['code']=='amendment_contract_conflict'
    assert 'unconfirmed' not in str(trace['findings'])
