"""A normal Live turn authors a detached native graph using actual editor operations."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


async def test_chat_authors_native_graph_then_revises_without_activation(monkeypatch, tmp_path):
    from agents.base_agent import AgentContext
    from app import main
    from app.controller import MainController
    from app.planning_recovery import CHECKPOINT

    from dataclasses import replace
    deps = main.controller._deps
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    c = MainController(replace(deps, run_root=paths.run_root, paths=paths))
    monkeypatch.setattr(main, "controller", c)
    c.prepare_live_gui()
    session = c._planning_session_id
    prompt1 = "압축 시험의 최대 힘을 조건별 3회 비교하는 경로를 설계해 줘. 분석 뒤 검토하고 끝내."
    prompt2 = "분석 뒤 지식 정리 단계를 추가해 줘."
    question = "왜 측정 조건을 같게 두나요?"
    model_calls = []
    gate, release = asyncio.Event(), asyncio.Event()
    broken_edit = False
    async def model(ctx, task, prompt, **kwargs):
        packet = json.loads(prompt)
        op = packet["operation"]
        model_calls.append(op)
        if op == "classify_chat_request":
            revising = bool(packet["pending_id"])
            result = {"intent": "revise_route_draft" if revising else "infer_experiment_route",
                      "pending_id": packet["pending_id"], "reason": "실험 계획을 편집하는 요청입니다."}
        elif op == "interpret_experiment_behavior":
            result = {"kind": "protocol_only", "language": "ko", "examples": [],
                      "explanation": "압축 시험의 절차와 종료 단계를 검토합니다."}
        elif op == "amend_experiment_graph":
            raise RuntimeError("No additional response recorded")
        elif op in {"infer_experiment_graph", "revise_experiment_graph"}:
            from tests.unit.test_inverse_live import proposal
            if not gate.is_set():
                gate.set()
                await release.wait()
            result = proposal("fixed")
            result["protocol"].update(replicates=3, sampling="각 조건별 시편 3회 측정", limitations=["압축 비교"])
            result["summary"] = result["graph_edit"]["title"] = "압축 최대 힘 비교"
            if op == "revise_experiment_graph":
                from tests.unit.test_operator_guided_build import branch
                stage = {"stage": "knowledge", "purpose": "분석 결과를 보존한다."}
                target = "unregistered_target" if broken_edit else "guardian"
                result = {"kind": "revise", "changes": [
                    {"op": "node", **stage},
                    {"op": "outbound", "source": "analysis", "routes": [branch("knowledge", "기록", default=True)]},
                    {"op": "outbound", "source": "knowledge", "routes": [branch(target, "검토", default=True)]},
                    {"op": "itinerary", "steps": [0, 1, 2, stage, 3, 4]}],
                    "goals": [{"quote": packet["request"], "changes": [0, 1, 2, 3], "reason": "분석 뒤 결과를 기록한다."}]}
        else:
            raise AssertionError(op)
        return SimpleNamespace(text=json.dumps(result,ensure_ascii=False), model="recorded-graph-designer",
            raw={"ax4lab_delivery": {"provider": "vllm", "endpoint": "endpoint:local-main",
                                    "model": "recorded-graph-designer", "response_id": "fixture-replay"}})
    monkeypatch.setattr(AgentContext,"complete",model)
    def forbidden(*a, **kw):
        pytest.fail("Graph authoring attempted to dispatch or execute.")
    for name in ("_plc_service_start_rejection","_handoff_planning_to_design","_run_test_mode_planning"):
        monkeypatch.setattr(c,name,forbidden)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url="http://fixture") as client:
        async def send(message, pending=None):
            body={"session_id":session,"message":message}
            if pending: body["expected_pending_id"]=pending
            return (await client.post("/api/planning/message",json=body)).json()
        async def view(digest, sid=session):
            return await client.get("/api/planning/route-design/ide",params={"session_id":sid,"route_review":digest})
        baseline=(await client.get("/api/graphs/utm_test_flow")).json()
        task=asyncio.create_task(send(prompt1))
        try:
            waiter = asyncio.create_task(gate.wait())
            done, _ = await asyncio.wait((waiter, task), timeout=12, return_when=asyncio.FIRST_COMPLETED)
            if waiter not in done:
                waiter.cancel()
                pytest.fail(f"Authorship never started: {model_calls}, {task.result().get('message') if task.done() else 'timeout'}")
            active=await view("pending")
            assert active.status_code == 202 and active.json()["status"]=="authoring_graph"
        finally:
            release.set()
        initial=await task
        assert initial["ok"], initial.get("message")
        pending=initial["session"]["state"]["pending_request"]
        first=pending["request"]["draft"]
        response=await view(first["digest"]); assert response.status_code==200,response.text
        native=response.json()
        assert native["compilation_status"] == "compiled", native.get("holds")
        graph=native["authored_graph"]
        assert graph["itinerary"] == ["idle", "equipment", "analysis", "guardian", "complete"]
        assert graph == first["authored_graph"] and graph["execution_enabled"] is False
        assert graph["program_digest"] == first["inverse_design"]["program_digest"]
        assert native["actions"] == first["inverse_design"]["program"]["actions"]
        assert (await view(first["digest"],"foreign-session")).status_code==409
        assert main.controller._planning_session_id==session
        changed=await send(prompt2,pending["pending_id"])
        assert changed["ok"],changed.get("message")
        second=changed["session"]["state"]["pending_request"]
        assert (await view(first["digest"])).status_code==409
        edited=second["request"]["draft"]
        assert edited["parent_digest"]==first["digest"]
        fresh=await view(edited["digest"]); assert fresh.status_code==200,fresh.text
        assert fresh.json()["authored_graph"]["itinerary"][-4:] == ["analysis", "knowledge", "guardian", "complete"]
        assert (await client.get("/api/graphs/utm_test_flow")).json()==baseline
        broken_edit=True
        assert not (await send(question,second["pending_id"]))["ok"]
        assert (await view(edited["digest"])).status_code==200
        data=json.loads((c._deps.run_root/CHECKPOINT).read_text())
        assert data["pending"] == second and not edited["authored_graph"]["execution_enabled"]
        restored=MainController(c._deps)
        restored._state.mode=c._state.mode
        restored.restore_live_research(session)
        monkeypatch.setattr(main,"controller",restored)
        reopened=await view(edited["digest"]); assert reopened.status_code==200,reopened.text
        assert reopened.json()["authored_graph"] == fresh.json()["authored_graph"]
        assert not c._run_task and not c._planning_handoff_task and not c._state.run_metadata.get("runtime_approvals")
        assert model_calls.count("infer_experiment_graph") == 1
        assert model_calls.count("revise_experiment_graph") >= 2
        if path:=os.getenv("AX4LAB_IDE_CAPTURE"):
            dest=Path(path).parent
            (dest/"agent-route.json").write_text(json.dumps({"session_id":session,"digest":first["digest"],
                        "endpoint":native,"edited_endpoint":fresh.json()},ensure_ascii=False))
            (dest/"ide-agent-session.json").write_text(json.dumps({"initial":initial["session"],"edited":changed["session"]},ensure_ascii=False))
