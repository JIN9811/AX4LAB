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
    prompt1 = "압축 시험의 최대 힘을 조건별 3회 비교하는 경로를 설계해 줘. 분석 뒤 바로 끝내."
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
            result = {"intent":"design_experiment_route", "pending_id":None, "reason":"실험 계획을 편집하는 요청입니다."}
        elif op == "author_experiment_route":
            extra = packet["request"] != prompt1
            stages = ["idle","equipment","analysis"] + (["knowledge"] if extra else []) + ["complete"]
            result = {"kind":"plan","language":"ko","summary":"압축 최대하중을 비교합니다.","graph_id":"utm_test_flow",
                      "steps":[{"stage":s,"purpose":f"{s} 실험 계획 검토"} for s in stages],
                      "protocol":{"question":"두 시편의 압축 최대 힘은 얼마인가?","factors":["시편"],
                                  "comparison":"조건별 독립 시편 비교","sampling":"시편당 최대 힘 1건",
                                  "replicates":3,"limitations":["모의 실험 계획"],
                                  "endpoints":[{"metric":"peak_force_n","unit":"N","stage":"analysis"}]}}
        elif op == "author_ide_graph":
            if not gate.is_set():
                gate.set()
                await release.wait()
            extra = packet["request"] != prompt1
            actions = [{"op":"add_node","stage":"equipment","purpose":"시편 압축 곡선을 얻는다."},
                       {"op":"add_node","stage":"analysis","purpose":"최대 힘을 비교한다."}]
            if extra:
                actions += [{"op":"add_node","stage":"knowledge","purpose":"비교 결과를 자료로 정리한다."}]
            actions += [{"op":"connect","source":"idle","target":"equipment","reason":"시편 확인 후 시험한다."},
                        {"op":"connect","source":"equipment","target":"analysis","reason":"측정 뒤 분석한다."}]
            if extra:
                actions += [{"op":"connect","source":"analysis","target":"knowledge","reason":"분석 근거를 기록한다."},
                            {"op":"connect","source":"knowledge","target":"complete","reason":"기록 후 종료한다."}]
            else:
                actions += [{"op":"connect","source":"analysis","target":"complete","reason":"이번 비교는 분석으로 완료된다."}]
            if broken_edit:
                actions[-1]["target"] = "unregistered_target"
            result = {"title":"압축 최대 힘 비교","actions":actions}
        else:
            raise AssertionError(op)
        return SimpleNamespace(text=json.dumps(result,ensure_ascii=False),model="recorded-graph-designer",raw={})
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
            await asyncio.wait_for(gate.wait(), 8)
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
        graph=native["ide_edit"]["graph"]
        assert graph["transitions"]["analysis"]=="complete"
        assert not any(n["stage"]=="knowledge" for n in graph["nodes"])
        assert first["ide_edit"]["graph_digest"]==native["ide_edit"]["graph_digest"]
        assert "graph" not in first["ide_edit"] and "action_bindings" not in first["ide_edit"]
        assert len(native["ide_edit"]["action_bindings"]) == len(native["ide_edit"]["actions"])
        assert (await view(first["digest"],"foreign-session")).status_code==409
        assert main.controller._planning_session_id==session
        changed=await send(prompt2,pending["pending_id"])
        assert changed["ok"],changed.get("message")
        second=changed["session"]["state"]["pending_request"]
        assert (await view(first["digest"])).status_code==409
        edited=second["request"]["draft"]
        assert edited["parent_digest"]==first["digest"]
        fresh=await view(edited["digest"]); assert fresh.status_code==200,fresh.text
        assert fresh.json()["ide_edit"]["graph"]["transitions"]["analysis"]=="knowledge"
        assert (await client.get("/api/graphs/utm_test_flow")).json()==baseline
        broken_edit=True
        assert not (await send(question,second["pending_id"]))["ok"]
        assert (await view(edited["digest"])).status_code==200
        data=json.loads((c._deps.run_root/CHECKPOINT).read_text())
        assert data["pending"]==second and "graph" not in data["pending"]["request"]["draft"]["ide_edit"]
        restored=MainController(c._deps)
        restored._state.mode=c._state.mode
        restored.restore_live_research(session)
        monkeypatch.setattr(main,"controller",restored)
        reopened=await view(edited["digest"]); assert reopened.status_code==200,reopened.text
        assert reopened.json()["ide_edit"]==fresh.json()["ide_edit"]
        assert not c._run_task and not c._planning_handoff_task and not c._state.run_metadata.get("runtime_approvals")
        assert model_calls.count("author_ide_graph")==3
        if path:=os.getenv("AX4LAB_IDE_CAPTURE"):
            dest=Path(path).parent
            (dest/"agent-route.json").write_text(json.dumps({"session_id":session,"digest":first["digest"],
                        "endpoint":native,"edited_endpoint":fresh.json()},ensure_ascii=False))
            (dest/"ide-agent-session.json").write_text(json.dumps({"initial":initial["session"],"edited":changed["session"]},ensure_ascii=False))
