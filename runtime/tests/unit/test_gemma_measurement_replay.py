"""Replay the authentic prior provider answer to verify what AX4LAB attributes to its author."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path

import httpx
from httpx import AsyncClient
import pytest
from tests.unit.test_inverse_live import no_answer_key
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_genuine_old_reply_does_not_select_missing_method(monkeypatch, tmp_path, planning_clients):
    from app import main
    from app.controller import MainController

    recording = json.loads((Path(__file__).parent / "fixtures/previous_gemma_reply.json").read_bytes())
    provider = recording["answers"]["infer_experiment_graph"]
    assert sha256(provider["text"].encode()).hexdigest() == "0b554c1c3a733322e90d9f05fd865c9f009d1b19457b052d2cf8db9fb2091a2b"
    original = json.loads(provider["text"])
    assert "method" not in original["protocol"]["endpoints"][0]
    assert original.get("study_id") is None
    deps = main.controller._deps
    endpoints, _, _ = planning_clients
    ctx = replace(deps.agent_context, primary_backends=endpoints.primary_backends,
                  model_routers=endpoints.model_routers, llm_lease=endpoints.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, agent_context=ctx, paths=paths, run_root=paths.run_root))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    calls = []

    async def transport(request):
        assert (request.method, request.url.host, request.url.path) == ("POST", "vllm.invalid", "/v1/chat/completions")
        packet = json.loads(json.loads(request.content)["messages"][-1]["content"])
        op = packet["operation"]
        calls.append(op)
        if op == "amend_experiment_graph":
            # A replay must not invent a correction from a provider that was never recorded.
            return httpx.Response(400, json={"error":"No recorded amendment"})
        if op == "infer_experiment_graph":
            no_answer_key(packet)
            assert "previous_agent_design" not in packet
        # This routing pass postdates the recording. The graph reply itself stays byte-identical.
        if op == "interpret_experiment_behavior":
            reply = {"response_id":"fixture-intent", "finish_reason":"stop",
                     "text":json.dumps({"kind":"protocol_only","language":"ko","examples":[],
                                        "explanation":"요청한 실험 절차를 검토합니다."})}
        else:
            reply = recording["answers"][op]
        return httpx.Response(200, json={"id": reply["response_id"], "model": "gemma4:31b",
            "choices": [{"message": {"content": reply["text"]}, "finish_reason": reply["finish_reason"]}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(transport), **kw))
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
        response = await client.post("/api/planning/message", json={"message": recording["question"],
            "backend": "vllm", "session_id": controller._planning_session_id})
        response.raise_for_status()
        data = response.json()
    assert calls == ["classify_chat_request", "interpret_experiment_behavior", "infer_experiment_graph",
                     "amend_experiment_graph"]
    assert data["ok"], data.get("message")
    draft = controller._planning_pending_request()["request"]["draft"]
    assert draft["inverse_design"]["provider_text_sha256"] == provider["content_sha256"]
    assert draft["inverse_design"]["program"] == original["graph_edit"]
    endpoint, = draft["protocol"]["endpoints"]
    assert endpoint["binding"] == "unverified" and not endpoint.get("method")
    assert draft["protocol_holds"] and draft["authored_graph"]["execution_enabled"] is False
    assert not controller._state.run_metadata.get("runtime_approvals") and not controller._run_task
    out = os.getenv("AX4LAB_ROUTE_CAPTURE")
    if out:
        Path(out).with_name("historical-answer-replay.json").write_text(json.dumps({
            "source": "Previous Gemma reply replayed offline; no fresh inference.",
            "provider_content_sha256": provider["content_sha256"], "endpoint": endpoint,
            "holds": draft["protocol_holds"], "compiler": draft["authored_graph"]["compiler"],
            "dispatch": False}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
