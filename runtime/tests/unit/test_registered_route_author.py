"""Trace the program's own route author to the HTTP boundary; the transport is inert."""
from dataclasses import replace
import json

import httpx
import pytest
from httpx import AsyncClient

from agents.core.orchestrator.agent import OrchestratorAgent
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("provider,fail", [("vllm", False), ("openai", False), ("vllm", True)])
async def test_live_calls_registered_owner_for_intent_and_graph(monkeypatch, tmp_path, planning_clients, provider, fail):
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    selected, _, _ = planning_clients
    ctx = replace(deps.agent_context, primary_backends=selected.primary_backends, model_routers=selected.model_routers,
                  llm_lease=selected.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs", memory_root=tmp_path / "memory")
    from utils.equipment_profiles import EquipmentProfileStore
    with EquipmentProfileStore(paths.memory_root).edit_selection() as catalog:
        catalog["experiment_robot"] = "rebot_b601_rs"
    controller = MainController(replace(deps, agent_context=ctx, run_root=paths.run_root, paths=paths))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    owner = controller._deps.agent_registry.get(controller._deps.orchestrator_agent_name)
    assert type(owner) is OrchestratorAgent
    operations = []

    async def intercept(request):
        assert request.url.host == provider + ".invalid" and request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        packet = json.loads(payload["messages"][-1]["content"])
        operation = packet["operation"]
        operations.append(operation)
        if operation == "classify_chat_request":
            answer = {"intent": "infer_experiment_route", "pending_id": None, "reason": "입력 경로 검사"}
        elif operation == "interpret_experiment_behavior":
            assert ctx.llm_lease.owners[-1] == owner.name
            answer = {"kind":"protocol_only", "language":"ko", "examples":[], "explanation":"시편 압축 비교"}
        else:
            assert operation == "infer_experiment_graph" and "inputs" in packet
            assert ctx.llm_lease.owners[-1] == owner.name
            assert not {"graphs", "editor_palette", "default_connections"}.intersection(packet["inputs"])
            assert packet["inputs"]["equipment"]["experiment_devices"] == {"robot": "rebot_b601_rs"}
            if fail:
                return httpx.Response(503, json={"error": {"message": "fixture-unavailable"}})
            # Only an availability/control-path test. No scientific plan is supplied.
            answer = {"kind": "clarify", "language": "ko", "summary": "추가 조건을 요청하는 테스트 응답입니다.", "steps": []}
        return httpx.Response(200, json={"id":"fixture-" + operation, "model": "offline-contract-model",
                             "choices":[{"message":{"content": json.dumps(answer, ensure_ascii=False)}}]})

    def prohibited(*args, **kwargs):
        pytest.fail("Route authoring entered the generic controller model helper or an execution path.")

    for name in ("_complete_live_planning_prompt","_handoff_planning_to_design","_run_test_mode_planning"):
        monkeypatch.setattr(controller, name, prohibited)
    monkeypatch.setattr(owner, "run", prohibited)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(intercept), **kw))
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        response = await client.post("/api/planning/message", json={"message": "유닛셀 최적화 실험 경로를 설계해 줘.",
            "session_id": controller._planning_session_id, "backend": provider})
    assert response.status_code == 200, response.text
    result = response.json()
    assert operations == ["classify_chat_request", "interpret_experiment_behavior", "infer_experiment_graph"]
    assert ctx.llm_lease.owners.count(owner.name) == 2
    assert not controller._run_task and not controller._planning_handoff_task
    assert not controller._state.run_metadata.get("runtime_approvals")
    if fail:
        assert not result["ok"] and not controller._planning_pending_request()
    else:
        assert result["ok"], result
        draft = result["session"]["state"]["pending_request"]["request"]["draft"]
        assert draft["inverse_design"]["author_agent"] == owner.name
        assert draft["kind"] == "clarify" and "ide_edit" not in draft
        assert draft["delivery"]["provider"] == provider
        assert draft["delivery"]["model"] == "offline-contract-model"
        assert draft["delivery"]["response_id"] == "fixture-infer_experiment_graph"
