"""Planning through the real ASGI router with transport replaced, devices denied."""
from contextlib import asynccontextmanager

import httpx
from httpx import AsyncClient
import pytest

from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
BRIEF = "/api/planning/route-design/brief"
VALIDATE = "/api/planning/route-design/validate"


@asynccontextmanager
async def session(monkeypatch, tmp_path, clients, provider="openai", switch=False):
    from app import main
    from app.chat_attachment_routes import chat_options

    ctx = clients[0]
    for key, adapter in ctx.primary_backends.items():
        for name, row in adapter._endpoint_routes.items():
            row.update(id=name, provider=key, capabilities={"text": True})
    ctx.primary_backends["openai"]._api_routing_enabled = provider == "openai"

    def respond(packet, count):
        if switch:
            ctx.primary_backends["openai"]._api_routing_enabled = False
        if packet["operation"] == "interpret_experiment_behavior":
            return {"kind":"protocol_only", "language":"ko", "examples":[], "explanation":"최대 힘 비교"}
        assert packet["operation"] == "infer_experiment_graph"
        return fixed_plan()

    async with recorded_operator(monkeypatch, tmp_path, clients, provider, scripted_reply=respond) as live:
        owner = live.controller
        snapshot = owner.planning_snapshot()["state"]
        body = dict(session_id=live.session, run_id=snapshot["run_id"], confirmed=True,
                    route_revision=chat_options(owner)["route_revision"], setup_revision=snapshot["setup"]["revision"],
                    goal="start", conditions="두 시편의 최대 압축력(N) 비교", references="table 7", unknowns="온도")
        async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
            yield live, body, client


@pytest.mark.parametrize("provider,goal", [("vllm","stop"), ("openai","start")])
async def test_handoff_is_never_a_command(monkeypatch, tmp_path, planning_clients, provider, goal):
    async with session(monkeypatch, tmp_path, planning_clients, provider) as (live, body, client):
        reply = await client.post(BRIEF, json={**body, "goal":goal})
        assert reply.status_code == 200, reply.text[:200]
        data = reply.json()
        assert data["ok"], data.get("message")
        draft = data["session"]["state"]["pending_request"]["request"]["draft"]
        text = draft["planning_brief"]["initial_request"]
        assert goal in text and "최대 압축력(N)" in text and "unverified" in text and "table 7" in text
        assert [p["operation"] for p in live.packets] == ["interpret_experiment_behavior", "infer_experiment_graph"]
        assert not draft["authored_graph"]["execution_enabled"]
        assert (await client.post(BRIEF, json=body)).status_code == 409
        assert live.controller._planning_pending_request()["request"]["draft"]["digest"] == draft["digest"]
        assert not live.controller._state.stop_requested


async def test_handoff_rejects_implicit_context_and_stale_requests(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients) as (live, body, client):
        for change in [{"confirmed":False}, {"confirmed":1}, {"history":[]}, {"goal":"   "},
                       {"references":"Authorization: Bearer private_test_token_123456789"}]:
            assert (await client.post(BRIEF, json={**body, **change})).status_code == 422, change
        for field in ("session_id","run_id","route_revision","setup_revision"):
            assert (await client.post(BRIEF, json={**body, field:body[field]+1 if field=="setup_revision" else "old"})).status_code == 409
        async with live.controller._planning_request_lock:
            assert (await client.post(BRIEF, json=body)).status_code == 409
        assert not live.packets and not live.controller._planning_pending_request()


async def test_endpoint_switch_does_not_publish_a_draft(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients, switch=True) as (live, body, client):
        reply = await client.post(BRIEF, json=body)
        assert reply.status_code == 409
        assert not live.controller._planning_pending_request()
        assert len(live.packets) == 1
