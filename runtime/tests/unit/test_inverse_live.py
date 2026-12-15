"""Blind Live proposal admission, persistence and independent provider-packet capture."""

import json
import os
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_gyroid_live_editor import CONNECTIONS, GRAPH, PURPOSES, STUDY

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]

REQUESTS = {
    "gyroid": ("전에 했던 Gyroid 유닛셀 실험 조건으로 압축 SEA가 큰 형상을 찾고 싶어. "
               "관측 결과로 다음 형상을 골라 반복하는 실험 경로를 설계해 줘. "
               "지금은 계획 검토만 하고, 준비가 확인되지 않은 조건은 표시해 줘."),
    "fixed": ("이미 준비된 두 종류의 30 mm Gyroid 시편을 각각 한 번 압축해 최대 힘(N)을 비교하고 "
              "결과를 남겨 줘. 새 시편을 만들거나 다음 형상을 고르는 반복은 필요 없어. "
              "지금은 경로 검토만 하고, 준비가 확인되지 않은 조건은 표시해 줘."),
}
CONFIRM = "이 계획을 확인합니다."
QUESTION = "재료의 탄성 복원이란 무엇인가요?"
CLARIFY = {"kind": "clarify", "language": "ko", "summary": "검토할 조건을 확인해 주세요.", "steps": []}


def proposal(case):
    # Positive/negative admission controls with known answers. These are never used as blind-model evidence.
    if case == "gyroid":
        nodes = ["design", "specimen", "vision", "manipulation", "equipment", "analysis", "knowledge", "bo"]
        pairs = CONNECTIONS
        itinerary = ["idle", "design", "specimen", "vision", "equipment", "analysis", "knowledge",
                     "bo", "guardian", "complete"]
        endpoint = {"metric": "specific_energy_absorption_j_per_g", "unit": "J/g",
                    "stage": "analysis", "method": "slicer_mass_loading_work_50pct.v1"}
        protocol = {"question": "어느 유닛셀의 압축 SEA가 큰가?", "factors": ["cell_size_mm", "wall_thickness_mm"],
                    "comparison": "30 mm 정육면체의 서로 다른 형상을 비교한다.", "endpoints": [endpoint],
                    "sampling": "0–15 mm 압축 일을 같은 시편의 슬라이서 질량으로 나눈다.",
                    "replicates": None, "limitations": ["조건별 독립 반복 수 미확인"]}
        title = "Gyroid 유닛셀 압축 SEA 최적화"
    else:
        nodes = ["equipment", "analysis"]
        pairs = [("idle", "equipment", "준비된 시편의 압축 조건을 확인한다."),
                 ("equipment", "analysis", "시편별 힘의 최댓값을 구한다."),
                 ("analysis", "guardian", "결과 출처와 품질을 검토한다."),
                 ("guardian", "complete", "단회 비교 결과를 보존한다.")]
        itinerary = ["idle", "equipment", "analysis", "guardian", "complete"]
        protocol = {"question": "두 시편의 최대 힘은 어떻게 다른가?", "factors": ["시편 종류"],
                    "comparison": "준비된 두 종류 시편을 비교한다.",
                    "endpoints": [{"metric": "peak_force_n", "unit": "N", "stage": "analysis"}],
                    "sampling": "시편 종류별 한 번씩 측정한다.", "replicates": 1, "limitations": ["단회 비교"]}
        title = "기존 시편 최대 힘 단회 비교"
    purposes = PURPOSES if case == "gyroid" else {"idle":"대상 시편을 확인한다.", "equipment":"시편별 힘을 측정한다.",
        "analysis":"각 시편의 최대 힘을 구한다.", "guardian":"품질과 보존 범위를 검토한다.", "complete":"종료한다."}
    actions = [{"op": "add_node", "stage": s, "purpose": purposes[s]} for s in nodes]
    actions.extend({"op": "connect", "source": a, "target": b, "reason": why} for a, b, why in pairs)
    return {"kind": "plan", "language": "ko", "summary": title, "steps": [{"stage": s, "purpose": purposes[s]}
            for s in itinerary], "protocol": protocol, "graph_edit": {"title": title, "actions": actions},
            **({"study_id": STUDY} if case == "gyroid" else {})}


def no_answer_key(packet):
    assert packet["operation"] in ("infer_experiment_graph", "amend_experiment_graph", "revise_experiment_graph")
    if packet["operation"] == "revise_experiment_graph":
        assert packet["owners"] and packet["previous"]["graph_edit"]
        assert not {"reference_graph", "comparisons", "previous_agent_design"} & packet.keys()
    else:
        assert packet["inputs"]["capabilities"]
    assert not ({"catalog", "editor_palette", "previous_actions"} & packet.keys())
    serialized = json.dumps(packet, ensure_ascii=False)
    for hidden in (GRAPH, "printer_pipeline", "utm_test_flow", '"default_connections"', '"source_graph"',
                   '"graph_version"', '"graph_digest"', '"retained_topology"', '"max_reported_observation"'):
        assert hidden not in serialized, hidden


@asynccontextmanager
async def live_route(monkeypatch, tmp_path, author, *, separate_study=None, scoped_edit=None):
    from agents.base_agent import AgentContext
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, run_root=paths.run_root, paths=paths))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    session = controller._planning_session_id
    calls = []
    packets = []

    async def complete(ctx, task, prompt, **kwargs):
        packet = json.loads(prompt)
        calls.append(packet["operation"])
        if packet["operation"] == "classify_chat_request":
            confirming = packet["message"] == CONFIRM
            intent = "question" if packet["message"] == QUESTION else (
                "confirm_pending" if confirming else "infer_experiment_route")
            if separate_study is not None and packet["message"] == separate_study:
                assert packet["pending_id"] is not None
                intent = "new_route_draft"
            elif scoped_edit is not None and packet["message"] == scoped_edit:
                assert packet["pending_id"] is not None
                intent = "revise_route_draft"
            assert intent in packet["response_schema"]["intent"]
            bind_pending = confirming or intent in ("new_route_draft", "revise_route_draft")
            result = {"intent": intent, "pending_id": packet["pending_id"] if bind_pending else None,
                      "reason": "테스트에서 요청 종류를 고정한다."}
        elif packet["operation"] == "answer_grounded_question":
            result = {"answer":"이 검토에 인용할 정의는 확인되지 않았습니다.",
                      "citation_ids": [], "owner_readback_owners": []}
        elif packet["operation"] == "interpret_experiment_behavior":
            # The intent pass precedes graph authorship. Do not consume a graph reply.
            result = {"kind": "protocol_only", "language": "ko", "examples": [],
                      "explanation": "요청한 실험 절차를 검토합니다."}
        else:
            no_answer_key(packet)
            packets.append(packet)
            result = author(packet)
        return SimpleNamespace(text=json.dumps(result, ensure_ascii=False), model="offline-response-replay",
                               raw={"ax4lab_delivery": {"provider": "vllm", "endpoint": "endpoint:local-main",
                                                        "model": "offline-response-replay", "response_id": "fixture-replay"}})

    def prohibited(*args, **kwargs):
        pytest.fail("An inverse review attempted execution.")

    monkeypatch.setattr(AgentContext, "complete", complete)
    for name in ("_plc_service_start_rejection", "_handoff_planning_to_design", "_run_test_mode_planning"):
        monkeypatch.setattr(controller, name, prohibited)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        async def post(message, pending=None):
            payload = {"message": message, "session_id": session}
            if pending:
                payload["expected_pending_id"] = pending["pending_id"]
            response = await client.post("/api/planning/message", json=payload)
            assert response.status_code == 200, response.text
            return response.json()

        async def editor(digest, session_id=session):
            return await client.get("/api/planning/route-design/ide",
                                    params={"session_id": session_id, "route_review": digest})

        yield SimpleNamespace(post=post, editor=editor, controller=controller, session=session, calls=calls,
                              packets=packets, client=client)
    for c in (controller, main.controller):
        assert not c._run_task and not c._planning_handoff_task
        assert not c._state.run_metadata.get("runtime_approvals")


def pending(body):
    assert body["ok"], body.get("message")
    return body["session"]["state"]["pending_request"]


def reopen(monkeypatch, c, session):
    from app import main
    from app.controller import MainController
    restored = MainController(c._deps)
    restored._state.mode = c._state.mode
    restored.restore_live_research(session)
    monkeypatch.setattr(main, "controller", restored)
    return restored


async def test_live_build_events_deliver_ordered_edits_without_model_text(monkeypatch, tmp_path):
    def author(packet):
        if packet["operation"] == "amend_experiment_graph":
            raise RuntimeError("Recorded amendment unavailable.")
        return proposal("gyroid")

    async with live_route(monkeypatch, tmp_path, author) as live:
        queue = live.controller.subscribe()
        try:
            first = pending(await live.post(REQUESTS["gyroid"]))
            events = []
            while not queue.empty():
                event = queue.get_nowait()
                if event["event_type"] == "route_design_progress":
                    events.append(event["payload"])
        finally:
            live.controller.unsubscribe(queue)
        assert events and all(row.get("session_id") == live.session for row in events)
        assert events[0]["status"] == "awaiting_model"
        assert events[-1]["status"] == "finished" and "build" not in events[-1]
        draft = first["request"]["draft"]
        assert events[-1].get("digest") == draft["digest"], "The IDE watcher must load the just-published review"
        expected = [{k: v for k, v in action.items() if k in ("op", "stage", "source", "target", "when")}
                    for action in draft["inverse_design"]["program"]["actions"]]
        assert len(expected) > 8
        assert next(e for e in events if e["status"] == "checking_transitions")["build"] == expected
        assert "route_design_build" not in live.controller.planning_snapshot()["state"]


async def test_exact_reference_and_divergent_revision_preserve_first_program(monkeypatch, tmp_path):
    from tests.unit.test_plan_revision_wire import fixed_plan

    new_study = ("별개의 새 실험을 처음부터 설계해 줘. 준비된 두 종류의 고무 쿠폰을 각각 한 번 압축해서 "
                 "최대 힘(N)을 비교하고 결과를 기록해 줘. 지금은 계획만 검토할게.")
    sequence = iter((proposal("gyroid"), fixed_plan()))

    def author(packet):
        # A bounded repair of the first draft must not consume the next operator-authored turn.
        if packet["operation"] == "amend_experiment_graph":
            raise RuntimeError("Recorded amendment unavailable.")
        assert packet["operation"] == "infer_experiment_graph"
        return next(sequence)

    async with live_route(monkeypatch, tmp_path, author, separate_study=new_study) as live:
        base = (await live.client.get("/api/graphs/" + GRAPH)).json()
        first = pending(await live.post(REQUESTS["gyroid"]))
        draft = first["request"]["draft"]
        inverse = draft["inverse_design"]
        assert inverse["status"] == "divergent" and inverse["graph_id"] is None
        comparison = next(row for row in inverse["comparisons"] if row["graph_id"] == GRAPH)
        assert comparison["default_topology_exact"] and not comparison["logical_contract"]["exact"]
        assert inverse["program_digest"] == fingerprint(proposal("gyroid")["graph_edit"])
        assert inverse["input_digest"] == fingerprint(live.packets[0])
        # Matching installed defaults does not supply the missing Guardian-to-success transition.
        assert draft["kind"] == "unmatched" and draft["protocol_holds"] and "authored_graph" not in draft
        assert inverse["proposed_protocol"].get("replicates") is None
        view = await live.editor(draft["digest"])
        assert view.status_code == 200
        projection = view.json()
        assert projection["compilation_status"] == "held" and "authored_graph" not in projection
        assert projection["uncompiled_graph"]["execution_enabled"] is False
        assert projection["actions"] == inverse["program"]["actions"]
        assert projection["holds"] == draft["protocol_holds"]
        assert [p["operation"] for p in live.packets] == ["infer_experiment_graph", "amend_experiment_graph"]
        assert (await live.editor(draft["digest"], "foreign")).status_code == 409
        answer = await live.post(QUESTION, first)
        assert answer["ok"] and live.controller._planning_pending_request() == first
        assert live.calls[-1] == "answer_grounded_question" and len(live.packets) == 2
        with monkeypatch.context() as scoped:
            scoped.setattr(live.controller._state, "device_health",
                           {**(live.controller._state.device_health or {}), "fixture-device": "unavailable"})
            stale_confirmation = await live.post(CONFIRM, first)
            assert not stale_confirmation["ok"] and len(live.packets) == 2
            assert live.controller._planning_pending_request() == first
            assert "reviewed_digest" not in first["request"]
        stale = await live.post(new_study, {"pending_id":"stale"})
        assert not stale["ok"] and len(live.packets) == 2

        second = pending(await live.post(new_study, first))
        changed = second["request"]["draft"]
        held = changed["inverse_design"]
        assert changed["parent_digest"] == draft["digest"] and changed["revision"] == draft["revision"] + 1
        assert held["status"] == "divergent"
        assert held["program"] == proposal("fixed")["graph_edit"] and not changed.get("ide_edit")
        assert held["program_digest"] == fingerprint(proposal("fixed")["graph_edit"])
        assert len(live.packets) == 3
        second_author = live.packets[2]
        assert second_author["operation"] == "infer_experiment_graph"
        assert held["input_digest"] == fingerprint(second_author)
        assert second_author["request"] == new_study
        assert changed["trigger"] == "new_experiment"
        assert "previous_operator_request" not in second_author and "previous_agent_design" not in second_author
        assert second_author["inputs"]["planning_brief"] == {"initial_request": new_study, "clarifications": []}
        assert second_author["inputs"]["studies"] == {}
        assert "previous_agent_design" not in live.packets[0]
        assert fingerprint(draft["inverse_design"]["program"]) == inverse["program_digest"]
        assert not changed.get("study_reference") and not changed.get("objective_hash")
        assert (await live.editor(draft["digest"])).status_code == 409
        assert (await live.editor(changed["digest"])).json()["authored_graph"] == changed["authored_graph"]
        assert (await live.client.get("/api/graphs/" + GRAPH)).json() == base
        assert live.calls.count("infer_experiment_graph") == 2
        assert "author_ide_graph" not in live.calls
        restored = reopen(monkeypatch, live.controller, live.session)
        assert restored._planning_pending_request() == second
        result = await live.post(CONFIRM, second)
        assert changed["protocol_holds"] == []
        assert result["ok"] and pending(result)["request"]["reviewed_digest"] == changed["digest"]
        assert len(live.packets) == 3 and not restored._state.run_metadata.get("runtime_approvals")


def output_folder():
    path = os.getenv("AX4LAB_INVERSE_CAPTURE")
    if not path:
        pytest.skip("Read-only evaluation artifacts are requested with --capture.")
    return Path(path).parent


def save_packet(path, value):
    if path.exists():
        assert json.loads(path.read_text()) == value, f"Blind input changed: {path.name}"
    else:
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


@pytest.mark.parametrize("case", REQUESTS)
async def test_export_blind_packets(case, monkeypatch, tmp_path):
    directory = output_folder()
    async with live_route(monkeypatch, tmp_path, lambda _: CLARIFY) as live:
        body = await live.post(REQUESTS[case])
        assert len(live.packets) == 1
        save_packet(directory / f"packet-{case}.json", live.packets[0])
        assert pending(body)["request"]["draft"]["kind"] == "clarify"


@pytest.mark.parametrize("case", REQUESTS)
async def test_ingest_blind_replies(case, monkeypatch, tmp_path):
    directory = output_folder()
    blind_input = json.loads((directory / f"packet-{case}.json").read_text())
    path = directory / f"reply-{case}.json"
    if not path.is_file():
        pytest.skip(f"Independent one-shot response {path.name} has not been provided.")
    response = json.loads(path.read_text())

    def independent(packet):
        assert packet == blind_input, "A stored response must be applied to its original blind prompt."
        return response

    async with live_route(monkeypatch, tmp_path, independent) as live:
        body = await live.post(REQUESTS[case])
        report = {"case":case, "input_digest":fingerprint(blind_input), "response_digest":fingerprint(response),
                  "author_calls":len(live.packets), "admitted":body["ok"], "message": body.get("message"),
                  "response_source":"independent response replayed at the provider boundary"}
        if body["ok"]:
            draft = pending(body)["request"]["draft"]
            (directory / f"{case}-live-session.json").write_text(
                json.dumps(body["session"], ensure_ascii=False, indent=2) + "\n")
            report.update(review_kind=draft["kind"], review_digest=draft["digest"],
                          inverse_design=draft.get("inverse_design"), protocol_holds=draft.get("protocol_holds", []))
            view = await live.editor(draft["digest"])
            report["native_editor_http"] = view.status_code
            if draft.get("authored_graph"):
                assert view.status_code == 200
                assert view.json()["actions"] == response["graph_edit"]["actions"]
            else:
                assert view.status_code == 409
        assert len(live.packets) == 1
        (directory / f"review-{case}.json").write_text(json.dumps(report,ensure_ascii=False,indent=2) + "\n")
