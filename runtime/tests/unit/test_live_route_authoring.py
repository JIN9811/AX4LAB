"""Exercise the normal in-process Live endpoint with a recording model and disabled transport."""
import asyncio
import json
import os
import re
from pathlib import Path
import time
from types import SimpleNamespace

import httpx
import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


# Independent model responses. The production editor must consume these graph
# actions, including node purposes and edge reasons that are absent from the itinerary.
MODEL_GRAPHS = {
    "utm_test_flow": {"title": "쿠폰 압축 실험", "actions": [
        {"op": "add_node", "stage": "equipment", "purpose": "시편별 힘과 변위 곡선을 보관합니다."},
        {"op": "add_node", "stage": "analysis", "purpose": "조건별 피크 힘을 산출합니다."},
        {"op": "add_node", "stage": "knowledge", "purpose": "표본 처리 조건과 함께 결과를 보존합니다."},
        {"op": "connect", "source": "idle", "target": "equipment", "reason": "준비된 시편을 측정 단계로 전달합니다."},
        {"op": "connect", "source": "equipment", "target": "analysis", "reason": "기록한 힘 곡선이 있어야 분석합니다."},
        {"op": "connect", "source": "analysis", "target": "knowledge", "reason": "단위가 확인된 분석값을 보관합니다."},
        {"op": "connect", "source": "knowledge", "target": "complete", "reason": "결과 기록이 끝나면 마칩니다."},
    ]},
    "printer_pipeline": {"title": "시편 제작 대안", "actions": [
        {"op": "add_node", "stage": "specimen", "purpose": "출력 조건에서 제작 경로를 검토합니다."},
        {"op": "connect", "source": "idle", "target": "specimen", "reason": "선택한 형상을 시편 단계에 전달합니다."},
        {"op": "connect", "source": "specimen", "target": "complete", "reason": "예상 시간을 기록하면 마칩니다."},
    ]},
}


def authored(graph, stages, summary):
    purposes = {"idle":"시편과 요청 내용을 확인합니다.", "equipment":"압축 곡선을 기록합니다.",
                "analysis":"수집한 곡선을 분석합니다.", "knowledge":"근거 자료를 정리합니다.",
                "specimen":"검토한 시편을 출력하는 단계입니다.", "complete":"결과와 산출물을 정리합니다."}
    measuring = "equipment" in stages
    protocol = {"question": "압축 시험에서 시편의 최대 힘은 얼마인가?" if measuring else "시편 제작에 걸릴 예상 시간은 얼마인가?",
                "factors": ["시편 형상"], "comparison": "동일 형상의 시편을 단일 조건에서 관찰합니다.",
                "endpoints": [{"metric": "peak_force_n" if measuring else "estimated_print_time_min",
                              "unit":"N" if measuring else "min", "stage":"analysis" if measuring else "specimen",
                              "operation": None}], "sampling":"시편별로 한 기록을 남깁니다.",
                "replicates":None, "limitations":["실측 전 검토용 계획입니다."]}
    return {"kind": "plan", "protocol":protocol, "language": "ko", "summary": summary, "graph_id": graph,
            "steps": [{"stage": s, "purpose": purposes.get(s,"검토 " + s)} for s in stages]}


async def test_chat_design_edit_environment_replan(monkeypatch, tmp_path):
    from dataclasses import replace
    from app import main
    from app.controller import MainController
    from agents.base_agent import AgentContext
    from app.planning_recovery import CHECKPOINT
    from app.route_authoring import verify_draft

    deps = main.controller._deps
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    c = MainController(replace(deps, run_root=paths.run_root, paths=paths))
    monkeypatch.setattr(main, "controller", c)
    c.prepare_live_gui()
    session = c._planning_session_id
    assert session
    reports = c._state.run_metadata.setdefault("availability_reports", {})
    now = time.time()
    reports["equipment_agent"] = {"utm_compression_cycle": {"owner": "equipment_agent", "capability": "utm_compression_cycle",
        "source": "synthetic", "run_id": c._state.run_id, "mode": c._state.mode.value, "cycle": c._state.loop_count,
        "observed_at": now-5, "expires_at": now+600, "evidence_refs": ["fixture:report"], "status": "ready"}}
    packets = []
    replies = ["설치 장비로 압축 실험 경로를 설계해줘", "기존 시편으로 바꾸고 두 번 측정하는 계획으로 수정해줘",
               "이 계획만 확인할게", "조건 다시 확인하고 현재 경로를 검토해줘", "현재 초안 확인", "이 초안을 닫아줘"]
    # Replicates are protocol annotations here; the path never fabricates an extra graph edge.
    async def model(self, task_type, prompt, **kwargs):
        p = json.loads(prompt)
        if p["operation"] == "classify_chat_request":
            msg = p["message"]
            intent = ("discard_route_draft" if msg == replies[5] else
                      "confirm_pending" if msg in replies[2:5] else "infer_experiment_route")
            if msg == replies[1]:
                intent = "revise_route_draft"
            elif msg == replies[0] and p["pending_id"]:
                intent = "new_route_draft"
            assert intent in p["response_schema"]["intent"]
            bound = intent in {"revise_route_draft", "new_route_draft", "confirm_pending"}
            data = {"intent":intent, "reason":"fixture", "pending_id": p["pending_id"] if bound else None}
        elif p["operation"] == "interpret_experiment_behavior":
            data = {"kind":"protocol_only", "language":"ko", "examples":[], "explanation":"시편 압축 비교"}
        elif p["operation"] == "revise_experiment_graph":
            packets.append(p)
            data = {"kind":"revise", "changes":[{"op":"protocol","field":"replicates","value":2}],
                    "goals":[{"quote":"두 번", "changes":[0],"reason":"반복 수 조정"}]}
        elif p["operation"] == "infer_experiment_graph":
            from tests.unit.test_plan_revision_wire import fixed_plan
            packets.append(p)
            data = fixed_plan()
            data["steps"][1]["operation"] = "utm_compression_cycle"
            data["protocol"]["endpoints"][0]["method"] = "peak_force.v1"
        else:
            raise AssertionError(p.get("operation"))
        return SimpleNamespace(text=json.dumps(data), model="recorded",
            raw={"ax4lab_delivery":{"provider":"vllm","model":"recorded","endpoint":"endpoint:local-main","response_id":"fixture"}})
    monkeypatch.setattr(AgentContext, "complete", model)
    def forbidden(*a, **kw): raise AssertionError("Route design must never dispatch")
    for fn in ("_plc_service_start_rejection","_handoff_planning_to_design","_run_test_mode_planning"):
        monkeypatch.setattr(c, fn, forbidden)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        live = await client.get("/live")
        assert live.status_code == 200 and 'id="live-route-planning"' in live.text
        for asset in ("styles.css", "planning.js", "experimental_route_planning.js"):
            assert re.search(r'(?:src|href)="/static/' + re.escape(asset) + r'\?v=[^"]+"', live.text)
        if capture := os.environ.get("AX4LAB_ROUTE_CAPTURE"):
            Path(capture).with_name("live-review.html").write_text(live.text)
        async def post(index, expected=None):
            body = {"session_id":session, "message":replies[index]}
            if expected: body["expected_pending_id"] = expected
            res = await client.post("/api/planning/message",json=body)
            assert res.status_code == 200, res.text
            return res.json()
        def pending(result):
            assert result["ok"],result.get("message")
            return result["session"]["state"]["pending_request"]
        first = pending(await post(0))
        assert first["purpose"] == "route_design"
        old = first["request"]["draft"]
        verify_draft(old)
        assert old["stages"][1]["report_source"] == "synthetic"
        assert old["authored_graph"]["execution_enabled"] is False
        assert len(old["authored_graph"]["edges"]) == 4
        assert not (await post(1))["ok"]
        second = pending(await post(1, first["pending_id"]))
        revised = second["request"]["draft"]
        assert revised["parent_digest"] == old["digest"] and revised["digest"] != old["digest"]
        assert revised["inverse_design"]["proposed_protocol"]["replicates"] == 2
        assert not (await post(2, first["pending_id"]))["ok"]
        confirmed = pending(await post(2, second["pending_id"]))
        assert confirmed["request"]["reviewed_digest"] == revised["digest"]
        assert len(packets) == 2
        reports["equipment_agent"]["utm_compression_cycle"]["status"] = "unavailable"
        assert c.planning_snapshot()["state"]["route_design_stale"]
        assert not (await post(3, second["pending_id"]))["ok"]
        assert c._planning_pending_request() == confirmed
        third = pending(await post(0, second["pending_id"]))
        latest = third["request"]["draft"]
        assert latest["trigger"] == "new_experiment"
        assert "reviewed_digest" not in third["request"]
        assert latest["parent_digest"] == revised["digest"]
        if output := os.environ.get("AX4LAB_ROUTE_CAPTURE"):
            Path(output).write_text(json.dumps({"initial":first,"edited":second,"alternative":third},ensure_ascii=False))
        assert json.loads((c._deps.run_root/CHECKPOINT).read_text())["pending"] == third
        from app.controller import MainController
        reopened = MainController(c._deps)
        reopened._state.mode = c._state.mode
        reopened.restore_live_research(session)
        restored = reopened.planning_snapshot()["state"]
        assert restored["pending_request"] == third
        assert restored["route_design_stale"]  # Owner reports do not become fresh through checkpoint restore.
        assert "runtime_approvals" not in c._state.run_metadata or not c._state.run_metadata["runtime_approvals"]
        assert not c._run_task and not c._planning_handoff_task
        assert latest["protocol_holds"]
        assert not (await post(4, third["pending_id"]))["ok"]
        assert "reviewed_digest" not in c._planning_pending_request()["request"]
        closed = await post(5, third["pending_id"])
        assert closed["ok"] and closed["session"]["state"]["pending_request"] is None, closed.get("message")


async def test_authored_branch_must_exist_and_retain_guard(monkeypatch):
    from app.bootstrap import load_runtime
    from app.route_authoring import build_draft, inventory
    c = load_runtime()
    configs, env, owners = inventory(c)
    def build(stages):
        return build_draft(c, authored("atr_closed_loop", stages, "경로 분기 확인"), configs, env, owners,
                           None, "initial_request", "recorded")
    stages = ["idle","design","specimen","vision","equipment","analysis","knowledge","bo","guardian","complete"]
    straight = build(stages)
    stages.insert(4,"manipulation")
    via_robot = build(stages)
    assert straight["graph_digest"] == via_robot["graph_digest"]
    assert any(e["condition"] == "next_stage:manipulation" for e in via_robot["transitions"])
    assert via_robot["transitions"][-1]["condition"] == "guardian_decision:stop"
    with pytest.raises(ValueError, match="Guardian|transition"):
        build(stages[:-2]+["complete"])
    with pytest.raises(ValueError, match="transition"):
        build(stages[:1]+stages[2:])
    with pytest.raises(ValueError):
        build(["idle","unregistered","guardian","complete"])


@pytest.mark.parametrize("changes_twice", [False, True])
async def test_report_changes_during_generation_discard_stale_reply(monkeypatch, changes_twice, tmp_path):
    from app.bootstrap import load_runtime
    from app.route_conversation import turn
    from app.route_authoring import scoped_reports
    from dataclasses import replace
    from app.controller import MainController
    deps = load_runtime()._deps
    paths = replace(deps.paths, run_root=tmp_path/"runs")
    c = MainController(replace(deps, paths=paths, run_root=paths.run_root))
    c.prepare_live_gui()
    c._planning_setup_projection()
    reached = asyncio.Event()
    release = asyncio.Event()
    calls = []
    from agents.base_agent import AgentContext
    async def model(self, task_type, prompt, **kwargs):
        packet = json.loads(prompt)
        calls.append(packet["operation"])
        reached.set()
        await release.wait()
        if changes_twice:
            c._state.device_health["printer"] = "offline"
        data = {"kind":"clarify","language":"ko","examples":[],"explanation":"가용 장비 보고를 확인해 주세요."}
        return SimpleNamespace(text=json.dumps(data), model="recorded",
            raw={"ax4lab_delivery":{"provider":"vllm","model":"recorded","endpoint":"endpoint:local-main","response_id":"fixture"}})
    monkeypatch.setattr(AgentContext, "complete", model)
    task = asyncio.create_task(turn(c,"장비에 맞는 실험 경로를 설계해 줘","design_experiment_route",c._planning_intake_scope()))
    await asyncio.wait_for(reached.wait(), 8)
    now=time.time()
    state=c._state
    report={"owner":"equipment_agent","capability":"compression","run_id":state.run_id,"cycle":state.loop_count,
            "mode":state.mode.value, "status":"ready","observed_at":now-60, "expires_at":now-1,"evidence_refs":["fixture:expiry"]}
    state.run_metadata["availability_reports"]={"equipment_agent":{"compression":report}}
    assert scoped_reports(c,["equipment_agent"])["equipment_agent"]["compression"]["status"] == "unknown"
    release.set()
    result = await task
    # Current v5 rejects stale evidence; it cannot silently re-author using different inputs.
    assert calls == ["interpret_experiment_behavior"]
    assert not result["ok"] and c._planning_pending_request() is None
    assert "changed" in result["message"]
    assert "route_design_activity" not in result["session"]["state"]
    report["run_id"]="another-run"
    assert scoped_reports(c,["equipment_agent"]) == {}


async def test_unknown_report_clarification_and_illegal_equipment_choice():
    from app.bootstrap import load_runtime
    from app.route_authoring import build_draft, inventory
    c = load_runtime()
    state = c._state
    state.run_metadata["availability_reports"] = {"equipment_agent": {"load": {
        "owner": "equipment_agent", "capability":"load", "run_id":state.run_id, "cycle":state.loop_count,
        "mode":state.mode.value, "observed_at":1, "expires_at":2, "evidence_refs":["fixture:expired"], "status":"ready"}}}
    configs, env, owners = inventory(c)
    assert env["owner_reports"]["equipment_agent"]["load"]["status"] == "unknown"
    data = authored("utm_test_flow",["idle","equipment","analysis","knowledge","complete"],"압축 시험")
    data["steps"][1]["operation"] = "load"
    with pytest.raises(ValueError,match="unknown"):
        build_draft(c,data,configs,env,owners,None,"initial_request","fixture")
    data["steps"][1]["operation"] = "unregistered-action"
    with pytest.raises(ValueError,match="absent"):
        build_draft(c,data,configs,env,owners,None,"initial_request","fixture")
    question = {"kind":"clarify","language":"ko","summary":"어떤 하중 범위를 검토할까요?","graph_id":None,"steps":[]}
    draft = build_draft(c,question,configs,env,owners,None,"initial_request","fixture")
    assert draft["stages"] == [] and draft["kind"] == "clarify"


async def test_legacy_checkpoint_restores_without_inventing_editor_actions(monkeypatch, tmp_path):
    from dataclasses import replace
    from app import main, planning_recovery
    from app.bootstrap import load_runtime
    from app.controller import MainController
    from app.planning_dialogue import dialogue_for
    from app.route_authoring import build_draft, inventory, verify_draft
    from orchestrator.approval_binding import fingerprint

    deps = load_runtime()._deps
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    c = MainController(replace(deps, paths=paths, run_root=paths.run_root))
    c.prepare_live_gui()
    c._planning_setup_projection()
    session_id = c._planning_session_id
    configs, env, owners = inventory(c)
    old = build_draft(c, authored("printer_pipeline", ["idle", "specimen", "complete"], "제작 경로를 검토합니다."),
                      configs, env, owners, None, "initial_request", "recorded-v2")
    assert "ide_edit" not in old
    old.update(run_id=c._state.run_id, session_id=session_id, setup_revision=c._setup_store().revision())
    old["digest"] = fingerprint({k: v for k, v in old.items() if k != "digest"})
    verify_draft(old)
    dialogue = dialogue_for(c)
    assert planning_recovery.start_turn(dialogue)
    c._record_planning_message({"role": "operator", "content": "제작 계획을 검토해 줘", "conversation_input": True})
    await c._append_planning_message({"role": "orchestrator", "content": old["summary"], "ok": True})
    dialogue.language = old["language"]
    dialogue.pending = {"kind": "conversation", "purpose": "route_design", "pending_id": "old-fixture-review",
                        "description": old["summary"], "request": {"draft": old}}
    await c.emit_runtime_event(event_type="route_design_recorded", message="Prior review restored for fixture.",
                               payload={"status": "proposed", "digest": old["digest"], "revision": old["revision"]})
    planning_recovery.finish_turn(dialogue, consumed=False)

    restored = MainController(c._deps)
    restored._state.mode = c._state.mode
    restored.restore_live_research(session_id)
    assert restored._planning_pending_request()["request"]["draft"] == old
    monkeypatch.setattr(main, "controller", restored)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        response = await client.get("/api/planning/route-design/ide",
                                    params={"session_id": session_id, "route_review": old["digest"]})
    assert response.status_code in {404, 409}, response.text
    assert "ide_edit" not in response.json()
    assert restored._planning_pending_request()["request"]["draft"] == old
    assert not restored._run_task and not restored._state.run_metadata.get("runtime_approvals")
