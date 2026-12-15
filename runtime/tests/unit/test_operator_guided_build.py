"""Exercise operator-requested graph edits through Live, provider transport, persistence and Runtime IDE.

Provider responses are recorded fixtures. No test below purports to measure live model authorship.
"""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

import httpx
from httpx import AsyncClient
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
FIRST = "준비된 두 고무 쿠폰의 최대 압축력(N)을 종류별 한 번씩 비교하는 검토용 실험 계획을 만들어 줘."
EDIT = ("방금 쿠폰 시험 계획에 비전 확인을 추가해 줘. 측정 전에는 위치를 확인하고, 시험기가 지그 비움 확인을 "
        "요청하면 영상으로 돌아가. 비움 전용 신호를 일반 위치 신호보다 먼저 평가하고 재확인이 필요하면 "
        "영상만 다시 확인해. 시험 조건과 시편별 결과 분석은 그대로 두고 지금은 계획만 검토할게.")
QUESTION = "재료의 탄성 복원이란 무엇인가요?"
AMBIGUOUS = "이거 바꿔 줘."
NEEDS_DETAIL = "확인 반복 단계를 바꿔 줘."
EDIT_QUESTION = "어떤 신호에서 재확인을 끝낼까요?"
NEW = "별도 실험에서 두 펌프의 흡입 소음을 dB(A)로 비교하는 계획을 검토하고 싶어."
NOISE_QUESTION = "소음계의 교정 상태와 측정 거리를 알려 주세요."


def branch(target, reason, *, when=None, default=False):
    return {"target": target, "when": when, "default_route": default, "reason": reason}


def edit_reply():
    confirmation = {"stage":"vision", "purpose":"쿠폰 위치와 요청된 지그 상태를 영상으로 확인한다."}
    return {"kind":"revise", "changes":[
        {"op":"node", **confirmation},
        {"op":"outbound", "source":"idle", "routes":[branch("vision", "측정 전에 쿠폰 위치를 확인한다.", default=True)]},
        {"op":"outbound", "source":"vision", "routes":[
            branch("vision", "지그 비움 확인이 미완료면 영상을 다시 확인한다.", when="utm_clear_next_stage:vision"),
            branch("analysis", "지그 비움이 확인되면 확보한 측정값을 분석한다.", when="utm_clear_next_stage:analysis"),
            branch("vision", "일반 위치 영상을 다시 확인한다.", when="next_stage:vision"),
            branch("equipment", "위치 확인에 따라 시험으로 진행한다.", when="next_stage:equipment", default=True),
        ]},
        {"op":"outbound", "source":"equipment", "routes":[
            branch("vision", "시편별 지그 비움 확인 요청을 보낸다.", when="utm_clear_next_stage:vision"),
            branch("analysis", "시편별 측정값을 분석한다.", default=True),
        ]},
        {"op":"itinerary", "steps":[0, confirmation, 1, 2, 3, 4]},
    ], "goals":[
        {"quote":"측정 전에는 위치를 확인하고", "changes":[0,1,4], "reason":"시편 위치 확인을 측정 앞에 배치한다."},
        {"quote":"비움 전용 신호를 일반 위치 신호보다 먼저 평가", "changes":[2,3],
         "reason":"영상 확인과 시험기 사이의 비움 분기를 일반 위치 확인과 구분한다."},
    ]}


@asynccontextmanager
async def recorded_operator(monkeypatch, tmp_path, clients, provider, *, delayed=False, scripted_reply=None):
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    routes = clients[0]
    agent_context = replace(deps.agent_context, model_router=routes.model_router, model_routers=routes.model_routers,
                            primary_backend=routes.primary_backend, primary_backends=routes.primary_backends,
                            fallback_backend=routes.fallback_backend, fallback_backends=routes.fallback_backends,
                            backend_fallbacks=routes.backend_fallbacks, llm_lease=routes.llm_lease)
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, paths=paths, run_root=paths.run_root, agent_context=agent_context))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    session = controller._planning_session_id
    packets, started, release = [], asyncio.Event(), asyncio.Event()
    initial, change = fixed_plan(), edit_reply()

    def unauthorized(*args, **kwargs):
        pytest.fail("A planning or review request reached the execution boundary.")
    initial_jobs = agent_context.tools.queue_status()
    monkeypatch.setattr(agent_context.tools.device_job_queue, "submit_sync", unauthorized)
    for name in ("_plc_service_start_rejection", "_handoff_planning_to_design", "_run_test_mode_planning"):
        monkeypatch.setattr(controller, name, unauthorized)

    async def record(req):
        packet = json.loads(json.loads(req.content)["messages"][-1]["content"])
        # The separate, citation-grounded Knowledge path uses the configured legacy API-first policy.
        destination = "openai" if packet["operation"] == "answer_grounded_question" else provider
        assert (req.method, req.url.host, req.url.path) == ("POST", destination + ".invalid", "/v1/chat/completions")
        packets.append(packet)
        op = packet["operation"]
        if scripted_reply is not None:
            reply = scripted_reply(packet, len(packets))
        elif op == "classify_chat_request":
            intent = {FIRST:"infer_experiment_route", EDIT:"revise_route_draft", QUESTION:"question",
                      AMBIGUOUS:"unclear", NEEDS_DETAIL:"revise_route_draft", NEW:"new_route_draft"}[packet["message"]]
            assert intent in packet["response_schema"]["intent"]
            scoped = intent in {"revise_route_draft", "new_route_draft"}
            reply = {"intent":intent, "pending_id":packet["pending_id"] if scoped else None, "reason":"recorded intent"}
        elif op == "interpret_experiment_behavior":
            reply = {"kind":"protocol_only", "language":"ko", "examples":[],
                     "explanation":"요청한 실험 절차를 검토합니다."}
        elif op == "answer_grounded_question":
            reply = {"answer":"이 검토에 인용할 정의는 확인되지 않았습니다.", "citation_ids":[], "owner_readback_owners":[]}
        elif op == "infer_experiment_graph":
            if packet["request"] == FIRST:
                assert len(packets) == 3
                reply = initial
            else:
                assert packet["request"] == NEW
                reply = {"kind":"clarify", "language":"ko", "summary":NOISE_QUESTION, "steps":[]}
        elif op == "revise_experiment_graph" and packet["request"] == NEEDS_DETAIL:
            assert packet["goal_link_version"] == 1 and packet["answer_to"]["text"] == initial["summary"]
            reply = {"kind":"clarify", "changes":[], "question":EDIT_QUESTION, "goals":[]}
        else:
            assert op == "revise_experiment_graph" and packet["request"] == EDIT
            started.set()
            if delayed:
                await asyncio.wait_for(release.wait(), timeout=8)
            reply = change
        content = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return httpx.Response(200, json={"id":f"fixture-{len(packets)}", "model":"offline-provider-contract",
            "choices":[{"message":{"content":content}, "finish_reason":"stop"}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: AsyncClient(transport=httpx.MockTransport(record), **kw))
    async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        async def post(message, *, expected=None, session_id=None):
            payload = {"session_id":session if session_id is None else session_id, "message":message, "backend":provider}
            if expected is not None:
                payload["expected_pending_id"] = expected
            return await client.post("/api/planning/message", json=payload)
        async def editor(digest, *, session_id=None):
            return await client.get("/api/planning/route-design/ide", params={
                "session_id":session if session_id is None else session_id, "route_review":digest})
        try:
            yield SimpleNamespace(post=post, editor=editor, controller=controller, session=session, packets=packets,
                                  initial=initial, change=change, started=started, release=release)
        finally:
            release.set()
            assert agent_context.tools.queue_status() == initial_jobs
            assert not controller._state.run_metadata.get("runtime_approvals")
            assert not controller._run_task and not controller._planning_handoff_task


@pytest.mark.parametrize("provider", ["vllm", "openai"])
async def test_operator_edits_a_full_registered_graph_via_live_and_restores_its_native_review(
        monkeypatch, tmp_path, planning_clients, provider):
    async with recorded_operator(monkeypatch, tmp_path, planning_clients, provider) as live:
        first_reply = await live.post(FIRST)
        first_reply.raise_for_status()
        original_item = pending(first_reply.json())
        original = original_item["request"]["draft"]
        assert original["authored_graph"]["execution_enabled"] is False
        first_view = (await live.editor(original["digest"])).json()
        assert first_view["compilation_status"] == "compiled"

        revised_reply = await live.post(EDIT, expected=original_item["pending_id"])
        revised_reply.raise_for_status()
        assert "revise_route_draft" in live.packets[3]["response_schema"]["intent"], (
            "The planning classifier never offered an explicit edit of the pending route.")
        revised_item = pending(revised_reply.json())
        draft = revised_item["request"]["draft"]
        assert [p["operation"] for p in live.packets] == [
            "classify_chat_request","interpret_experiment_behavior","infer_experiment_graph",
            "classify_chat_request","interpret_experiment_behavior","revise_experiment_graph"]
        packet = live.packets[-1]
        assert packet["base"]["parent_digest"] == original["digest"]
        assert packet["base"]["effective_digest"] == original["inverse_design"]["response_digest"]
        assert packet["goal_link_version"] == 1 and packet["answer_to"] == {"kind":"proposal","text":original["summary"]}
        assert packet["previous"]["graph_edit"] == live.initial["graph_edit"]
        assert not {"graph_digest", "stage_dispatch", "catalog", "editor_palette", "reference_graph"} & packet.keys()
        assert draft["parent_digest"] == original["digest"] and draft["revision"] == original["revision"] + 1
        assert draft["digest"] != original["digest"] and revised_item["pending_id"] != original_item["pending_id"]
        assert "reviewed_digest" not in revised_item["request"]
        record = draft["inverse_design"]
        assert record["response_composition"] == "operator_edit"
        receipt = record["operator_edit"]
        assert json.loads(receipt["provider_text"]) == live.change
        assert sha256(receipt["provider_text"].encode()).hexdigest() == receipt["provider_text_sha256"]
        assert receipt["delivery"]["provider"] == provider
        assert receipt["answer_digest"] == fingerprint(EDIT)
        for goal in receipt["goals"]:
            assert EDIT[goal["start"]:goal["end"]] == goal["quote"]
        assert {i for goal in receipt["goals"] for i in goal["changes"]} == set(range(len(live.change["changes"])))
        assert record["proposed_protocol"] == original["inverse_design"]["proposed_protocol"]
        assert record["design_basis"] == original["inverse_design"]["design_basis"]

        restored = reopen(monkeypatch, live.controller, live.session)
        assert restored._planning_pending_request()["request"]["draft"] == draft
        response = await live.editor(draft["digest"])
        assert response.status_code == 200, response.text
        view = response.json()
        assert view["compilation_status"] == "compiled" and view["draft_digest"] == draft["digest"]
        graph = view["authored_graph"]
        assert graph["execution_enabled"] is False and graph["compiler"] == "langgraph.StateGraph"
        assert graph["program_digest"] == fingerprint(record["program"])
        assert view["actions"] == record["program"]["actions"]
        projection = view["operator_revision"]
        assert projection["parent_digest"] == original["digest"] and projection["request"] == EDIT
        assert projection["action_changes"] == receipt["action_changes"]
        assert "provider_text" not in json.dumps(projection)
        assert graph["itinerary"] == ["idle","vision","equipment","analysis","guardian","complete"]
        for edit in live.change["changes"]:
            if edit["op"] == "outbound":
                expected = [{**route,"source":edit["source"]} for route in edit["routes"]]
                expected = [{k:v for k,v in route.items() if v is not None} for route in expected]
                assert [e for e in graph["edges"] if e["source"] == edit["source"]] == expected
        initial_edges = first_view["authored_graph"]["edges"]
        for stage in ("analysis", "guardian"):
            assert [e for e in graph["edges"] if e["source"]==stage] == [e for e in initial_edges if e["source"]==stage]
        assert (await live.editor(original["digest"])).status_code == 409
        assert (await live.editor(draft["digest"], session_id="foreign-live-session")).status_code == 409

        foreign = await live.post(EDIT, expected=revised_item["pending_id"], session_id="foreign-live-session")
        assert (foreign.status_code == 403 or (foreign.status_code == 200 and not foreign.json()["ok"]))
        assert "session" not in foreign.json() and len(live.packets) == 6
        assert restored._planning_pending_request()["request"]["draft"]["digest"] == draft["digest"]

        replay = await live.post(EDIT, expected=original_item["pending_id"])
        assert not replay.json()["ok"] and restored._planning_pending_request() == revised_item
        assert len(live.packets) == 6 and not restored._state.run_metadata.get("runtime_approvals")


async def test_model_reply_cannot_land_after_the_review_scope_changes_in_flight(
        monkeypatch, tmp_path, planning_clients):
    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", delayed=True) as live:
        current = pending((await live.post(FIRST)).json())
        original = deepcopy(current)
        task = asyncio.create_task(live.post(EDIT, expected=current["pending_id"]))
        try:
            await asyncio.wait_for(live.started.wait(), timeout=5)
            assert live.controller._planning_pending_request() == original
            live.controller._state.safe_stop_requested = True
        finally:
            live.release.set()
            response = await task
        assert not response.json()["ok"]
        assert len(live.packets) == 6
        assert live.controller._planning_pending_request() == original
        assert not live.controller._state.run_metadata.get("runtime_approvals")


async def test_questions_edit_clarification_and_a_new_study_do_not_share_an_edit_or_approval(
        monkeypatch, tmp_path, planning_clients):
    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm") as live:
        current = pending((await live.post(FIRST)).json())
        pending_id = current["pending_id"]
        draft = current["request"]["draft"]
        question = (await live.post(QUESTION, expected=pending_id)).json()
        assert question["ok"] and live.controller._planning_pending_request() == current
        assert question["citation_metadata"]["authority"] == "reference_only" and question["sources"] == []
        assert question["answer"] == question["message"] and "provide a grounded answer" in question["answer"]
        assert [p["operation"] for p in live.packets[-2:]] == ["classify_chat_request", "answer_grounded_question"]
        assert live.packets[-1]["message"] == QUESTION and live.packets[-1]["owner_readbacks"] == []
        ambiguous = (await live.post(AMBIGUOUS, expected=pending_id)).json()
        assert not ambiguous["ok"] and live.controller._planning_pending_request() == current
        assert live.packets[-1]["operation"] == "classify_chat_request"

        clarified = (await live.post(NEEDS_DETAIL, expected=pending_id)).json()
        assert clarified["status"] == "route_edit_clarification" and clarified["message"] == EDIT_QUESTION
        held = pending(clarified)
        assert held["pending_id"] != pending_id and held["request"]["draft"] == draft
        assert held["request"]["edit_question"] == {
            "parent_digest":draft["digest"], "requested_change":NEEDS_DETAIL, "question":EDIT_QUESTION}
        assert "reviewed_digest" not in held["request"]

        packet_count = len(live.packets)
        stale = (await live.post(NEW, expected=pending_id)).json()
        assert not stale["ok"] and live.controller._planning_pending_request() == held and len(live.packets) == packet_count
        fresh = pending((await live.post(NEW, expected=held["pending_id"])).json())
        assert fresh["pending_id"] not in (pending_id, held["pending_id"]) and "reviewed_digest" not in fresh["request"]
        assert fresh["request"]["draft"]["kind"] == "clarify" and fresh["request"]["draft"]["summary"] == NOISE_QUESTION
        author = live.packets[-1]
        assert author["operation"] == "infer_experiment_graph" and author["request"] == NEW
        assert "previous_agent_design" not in author and "previous_operator_request" not in author
        assert FIRST not in json.dumps(author, ensure_ascii=False) and EDIT_QUESTION not in json.dumps(author, ensure_ascii=False)
