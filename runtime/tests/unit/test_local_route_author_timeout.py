"""Bound only the selected local graph author, including its shared-model queue."""
import asyncio
from dataclasses import replace
import json

import httpx
import pytest
from httpx import AsyncClient

from agents.base_agent import primary_planning_backend
from backends.llm_lease import LLMLeaseCoordinator
from backends.prompt_registry import PlanningPurpose
from tests.unit.test_primary_planning_backend import planning_clients

PROFILE = "AX4LAB_VLLM_ROUTE_AUTHOR_TIMEOUTS"
LOCAL = "http://127.0.0.1:8001/v1"


@pytest.fixture
def scoped(monkeypatch, planning_clients):
    ctx, _, _ = planning_clients
    for key in ("VLLM_TIMEOUT_S", "AUTONOMOUS_PLANNING_PRIMARY_TIMEOUT_S"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(PROFILE, '{"gemma4:31b":1800}')
    ctx.primary_backends["vllm"]._endpoint_routes["local-main"]["base_url"] = LOCAL
    calls = []

    async def record(request):
        body = json.loads(request.content)
        packet = json.loads(body["messages"][-1]["content"])
        operation = packet["operation"]
        calls.append((operation, request.extensions["timeout"], body))
        reply = ({"intent": "design_experiment_route", "pending_id": None, "reason": "Fixture"}
                 if operation == "classify_chat_request" else
                 {"kind": "clarify", "summary": "측정 단위를 알려 주세요.", "language": "ko", "steps": []})
        return httpx.Response(200, json={"id": "fixture", "model": body["model"],
                                         "choices": [{"message": {"content": json.dumps(reply)}}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(record), **kw))
    return ctx, calls


def invoke(ctx, **kwargs):
    return ctx.complete("orchestrator_plan", '{"operation":"infer_experiment_graph"}',
                        planning_purpose=PlanningPurpose.INVERSE_ROUTE, owner="orchestrator_agent", **kwargs)


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("configured,expected", [(240, 1800), (75, 75)])
async def test_live_request_uses_distinct_author_and_classifier_limits(scoped, tmp_path, monkeypatch, configured, expected):
    from app import main
    from app.controller import MainController

    ctx, calls = scoped
    deps = main.controller._deps
    ctx = replace(deps.agent_context, primary_backends=ctx.primary_backends,
                  model_routers=ctx.model_routers, llm_lease=ctx.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, agent_context=ctx, paths=paths, run_root=paths.run_root,
                                        system_config={**deps.system_config, "planning_primary_timeout_seconds": configured}))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        response = await client.post("/api/planning/message", json={
            "session_id": controller._planning_session_id, "message": "냉각액 농도에 따른 지시약의 색 변화를 비교하는 실험 경로를 설계해 줘.",
            "backend": "vllm"})
    assert response.status_code == 200 and response.json()["ok"], response.text
    assert [row[0] for row in calls] == ["classify_chat_request", "infer_experiment_graph"]
    assert calls[0][1]["read"] == 300
    assert expected - 1 < calls[1][1]["read"] <= expected
    assert all(calls[1][1][key] == 300 for key in ("connect", "write", "pool"))
    assert "timeout" not in str(calls[1][2]["metadata"])
    assert calls[1][2]["max_tokens"] == 4096
    assert not controller._state.run_metadata.get("runtime_approvals")
    assert not controller._run_task and not controller._planning_handoff_task


@pytest.mark.asyncio
async def test_explicit_limits_and_registered_local_model(scoped, monkeypatch):
    ctx, calls = scoped
    with primary_planning_backend("vllm"):
        monkeypatch.setenv("VLLM_TIMEOUT_S", "92")
        monkeypatch.setenv("AUTONOMOUS_PLANNING_PRIMARY_TIMEOUT_S", "78")
        await invoke(ctx)
        assert 77 < calls[-1][1]["read"] <= 78
        await invoke(ctx, timeout_s=5)
        assert 4 < calls[-1][1]["read"] <= 5
        for profile, endpoint in [('{"other":1500}', LOCAL), ('{"gemma4:31b":1500}', "https://remote.invalid/v1")]:
            monkeypatch.setenv(PROFILE, profile)
            ctx.primary_backends["vllm"]._endpoint_routes["local-main"]["base_url"] = endpoint
            await invoke(ctx)
            assert calls[-1][1]["read"] == 300
        ctx.primary_backends["vllm"]._endpoint_routes["local-main"]["base_url"] = LOCAL
        ctx.primary_backends["vllm"]._timeout_s = 4
        await invoke(ctx)
        assert 3 < calls[-1][1]["read"] <= 4
    with primary_planning_backend("openai"):
        await invoke(ctx)
        assert calls[-1][1]["read"] == ctx.primary_backends["openai"]._timeout_s


@pytest.mark.asyncio
async def test_lease_wait_expires_without_new_provider_request(scoped):
    ctx, calls = scoped
    ctx.llm_lease = LLMLeaseCoordinator()
    with primary_planning_backend("vllm"):
        async with ctx.llm_lease.acquire(1, "already-active"):
            author = asyncio.create_task(invoke(ctx, timeout_s=0.03))
            try:
                done, _ = await asyncio.wait({author}, timeout=0.4)
                assert done, "Shared-model lease wait exceeded the author deadline."
                with pytest.raises(TimeoutError):
                    await author
            finally:
                author.cancel()
                await asyncio.gather(author, return_exceptions=True)
            assert ctx.llm_lease.status()["active_owner"] == "already-active"
            assert not ctx.llm_lease.status()["waiting"]
    assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ['{"gemma4:31b":false}', '{"gemma4:31b":1801}', '{"gemma4:31b":0}', '{'])
async def test_invalid_profile_fails_before_lease_or_transport(scoped, monkeypatch, value):
    ctx, calls = scoped
    monkeypatch.setenv(PROFILE, value)
    with pytest.raises(ValueError), primary_planning_backend("vllm"):
        await invoke(ctx)
    assert not calls and not ctx.llm_lease.owners


@pytest.mark.asyncio
async def test_unconfigured_model_or_other_owner_keeps_original_deadline(scoped, monkeypatch):
    ctx, calls = scoped
    with primary_planning_backend("vllm"):
        await ctx.complete("orchestrator_plan", '{"operation":"other"}', owner="another_owner",
                           planning_purpose=PlanningPurpose.INVERSE_ROUTE)
        assert calls[-1][1]["read"] == 300
        monkeypatch.delenv(PROFILE)
        await invoke(ctx)
        assert calls[-1][1]["read"] == 300
