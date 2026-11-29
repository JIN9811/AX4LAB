"""Inspect the real Live handoff between registered owners at a recorded model boundary."""
from dataclasses import replace
import json
import os
from pathlib import Path

import httpx
import pytest
from httpx import AsyncClient

from agents.core.knowledge.agent import KnowledgeAgent
from agents.core.orchestrator.agent import OrchestratorAgent
from tests.unit.test_authored_route_flow import fixture_program
from tests.unit.test_inverse_live import REQUESTS, no_answer_key
from tests.unit.test_primary_planning_backend import planning_clients

STUDY = "E-INSPECT-CAMPAIGN-001"
NO_REFERENCE = "냉각액 농도에 따른 지시약의 색 변화를 비교하는 실험 경로를 설계해 줘."

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


@pytest.mark.parametrize("provider,scenario", [
    ("vllm", "matched"), ("openai", "matched"), ("vllm", "unavailable"),
    ("vllm", "no_match"), ("vllm", "unsupported_citation"), ("vllm", "contrary_method"),
])
async def test_registered_knowledge_to_orchestrator_wire(monkeypatch, tmp_path, planning_clients, provider, scenario):
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    providers, _, _ = planning_clients
    ctx = replace(deps.agent_context, primary_backends=providers.primary_backends,
                  model_routers=providers.model_routers, llm_lease=providers.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, agent_context=ctx, paths=paths, run_root=paths.run_root))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    registry = controller._deps.agent_registry
    knowledge = registry.get("knowledge_agent")
    author = registry.get(deps.orchestrator_agent_name)
    assert type(knowledge) is KnowledgeAgent and type(author) is OrchestratorAgent
    timeline = []
    packets = []
    retrieve = knowledge.get_route_evidence

    def record_lookup(*args, **kwargs):
        timeline.append("knowledge.get_route_evidence")
        return retrieve(*args, **kwargs)

    monkeypatch.setattr(knowledge, "get_route_evidence", record_lookup)

    def forbidden(*args, **kwargs):
        pytest.fail("Read-only route review reached an execution or persistence hook.")

    monkeypatch.setattr(knowledge, "run", forbidden)
    monkeypatch.setattr(author, "run", forbidden)
    for name in ("_handoff_planning_to_design", "_run_test_mode_planning"):
        monkeypatch.setattr(controller, name, forbidden)

    if scenario == "unavailable":
        active = set(registry.active_names()) - {knowledge.name}
        monkeypatch.setattr(registry, "active_names", lambda: sorted(active))

    async def record(request):
        assert (request.method, request.url.host, request.url.path) == (
            "POST", provider + ".invalid", "/v1/chat/completions")
        packet = json.loads(json.loads(request.content)["messages"][-1]["content"])
        operation = packet["operation"]
        timeline.append(operation)
        if operation == "classify_chat_request":
            reply = {"intent": "design_experiment_route", "pending_id": None, "reason": "Recorded planning intent"}
        else:
            no_answer_key(packet)
            assert ctx.llm_lease.owners[-1] == author.name
            assert "knowledge.get_route_evidence" in timeline[:-1], "Knowledge must deliver evidence before authorship."
            packets.append(packet)
            delivered = packet["inputs"]["knowledge_evidence"]
            assert delivered["owner"] == knowledge.name
            if scenario == "no_match":
                assert delivered["status"] == "no_match" and not delivered["sources"]
            else:
                assert delivered["status"] == "retrieved"
                sources = {row["source_id"]: row for row in delivered["sources"]}
                assert STUDY in sources
                row = sources[STUDY]
                assert row["revision"]
                facts = row.get("facts") or packet["inputs"]["studies"][STUDY]
                assert facts["mass_source"] == "slicer" and facts["compression_window_mm"] == [0, 15]
            reply = {"kind": "clarify", "language": "ko", "steps": [], "summary": "조건별 독립 반복 수를 알려 주세요."}
            if scenario != "no_match":
                reply = fixture_program("gyroid")
                if scenario == "contrary_method":
                    reply["protocol"]["endpoints"][0]["method"] = "cas_mass_loading_work.v1"
                reply["evidence_ids"] = (["unknown-source"] if scenario == "unsupported_citation"
                                         else [STUDY] if provider == "vllm" else [])
        return httpx.Response(200, json={"id": "recorded-" + operation, "model": "fixture",
                                          "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(record), **kw))
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        response = await client.post("/api/planning/message", json={
            "session_id": controller._planning_session_id, "message": NO_REFERENCE if scenario == "no_match" else REQUESTS["gyroid"], "backend": provider})
    assert response.status_code == 200
    body = response.json()
    assert not controller._state.run_metadata.get("runtime_approvals")
    assert not controller._run_task and not controller._planning_handoff_task

    if scenario == "unavailable":
        assert not body["ok"] and not packets and not controller._planning_pending_request()
        return
    if scenario == "unsupported_citation":
        assert not body["ok"] and len(packets) == 1 and not controller._planning_pending_request()
        return
    assert body["ok"], body.get("message")
    pending = controller._planning_pending_request()
    draft = pending["request"]["draft"]
    consulted = draft["knowledge_evidence"]
    assert consulted["owner"] == knowledge.name and draft["inverse_design"]["author_agent"] == author.name
    assert "reviewed_digest" not in pending["request"]
    assert len(packets) == 1 and ctx.llm_lease.owners.count(author.name) == 1
    if scenario == "no_match":
        assert consulted["status"] == "no_match" and not consulted["sources"] and not consulted["cited_source_ids"]
        return
    assert consulted["status"] == "retrieved" and consulted["selected_study_id"] == STUDY
    assert consulted["cited_source_ids"] == ([STUDY] if provider == "vllm" else [])
    assert any(source["source_id"] == STUDY and source["revision"] for source in consulted["sources"])
    assert draft["authored_graph"]["execution_enabled"] is False

    if scenario == "contrary_method":
        assert any("slicer" in hold.lower() for hold in draft["protocol_holds"])
        return

    capture = os.environ.get("AX4LAB_ROUTE_CAPTURE")
    if capture:
        (Path(capture).parent / f"knowledge-{provider}.json").write_text(json.dumps({
            "source": "Synthetic provider response, registered AX4LAB agents and actual Live API",
            "draft": draft
        }, ensure_ascii=False))
