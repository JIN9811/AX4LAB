"""Exercise a proposed design choice and the operator's short answer through the public planning API."""
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import FIRST, branch, recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
DISCUSS = "시편 위치가 틀릴 수 있어. 추가 확인 방법을 제안해 줘."
CHOICE = "작업자가 위치를 기록하는 안과 비전으로 확인하는 안이 있습니다. 어떤 쪽으로 설계할까요?"
ANSWER = "두 번째로 해 줘."


@pytest.mark.parametrize("provider", ["vllm", "openai"])
async def test_answer_to_agent_proposal_builds_canvas_after_reopen(monkeypatch, tmp_path, planning_clients, provider):
    def respond(packet, _):
        op = packet["operation"]
        if op == "classify_chat_request":
            initial = packet["message"] == FIRST
            if packet["message"] == ANSWER:
                assert packet["context"]["pending_request"]["request"]["edit_question"] == CHOICE
                assert "confirm_pending" not in packet["response_schema"]["intent"]
                assert "start_run" not in packet["response_schema"]["intent"]
            return {"intent": "infer_experiment_route" if initial else "revise_route_draft",
                    "pending_id": None if initial else packet["pending_id"], "reason": "fixture intake"}
        if op == "infer_experiment_graph":
            return fixed_plan()
        assert op == "revise_experiment_graph"
        if packet["request"] == DISCUSS:
            assert packet["answer_to"] == {"kind": "proposal", "text": packet["previous"]["summary"]}
            return {"kind":"clarify", "changes":[], "goals":[], "question":CHOICE}
        assert packet["request"] == ANSWER
        assert packet["answer_to"] == {"kind":"clarification", "text":CHOICE}
        assert packet["planning_brief"]["clarifications"][-1] == {
            "requested_change":DISCUSS, "question":CHOICE, "answer":ANSWER}
        stage = {"stage":"vision", "purpose":"쿠폰의 시험 전 위치를 영상으로 확인한다."}
        return {"kind":"revise", "changes":[{"op":"node", **stage},
            {"op":"outbound", "source":"idle", "routes":[branch("vision","촬영",default=True)]},
            {"op":"outbound", "source":"vision", "routes":[branch("equipment","시험 준비 확인",default=True)]},
            {"op":"itinerary", "steps":[0, stage, 1, 2, 3, 4]}],
            "goals":[{"quote":"두 번째", "changes":[0,1,2,3], "reason":"선택한 확인 방식을 측정 전 단계로 사용한다."}]}

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, provider, scripted_reply=respond) as live:
        first = pending((await live.post(FIRST)).json())
        asked = (await live.post(DISCUSS, expected=first["pending_id"])).json()
        assert asked["ok"] and asked["status"] == "route_edit_clarification" and asked["message"] == CHOICE
        selected = pending(asked)
        assert selected["pending_id"] != first["pending_id"]
        assert selected["request"]["draft"] == first["request"]["draft"]
        restored = reopen(monkeypatch, live.controller, live.session)
        assert restored._planning_pending_request() == selected
        stale = (await live.post(ANSWER, expected=first["pending_id"])).json()
        assert not stale["ok"] and restored._planning_pending_request() == selected
        ready = (await live.post(ANSWER, expected=selected["pending_id"])).json()
        assert ready["ok"], ready.get("message")
        draft = pending(ready)["request"]["draft"]
        assert draft["parent_digest"] == first["request"]["draft"]["digest"]
        view = (await live.editor(draft["digest"])).json()
        assert view["compilation_status"] == "compiled"
        assert view["operator_revision"]["answer_to"] == {"kind":"clarification","text":CHOICE}
        assert view["operator_revision"]["answer_digest"] == fingerprint(ANSWER)
        assert view["operator_revision"]["goals"][0]["quote"] == "두 번째"
        assert ("vision","equipment") in [(edge["source"],edge["target"]) for edge in view["authored_graph"]["edges"]]
        assert not view["authored_graph"]["execution_enabled"] and "reviewed_digest" not in pending(ready)["request"]
        assert not restored._state.run_metadata.get("runtime_approvals") and not restored._run_task


async def test_ambiguous_answer_keeps_the_proposal_and_earlier_choices(monkeypatch, tmp_path, planning_clients):
    second_question = "그대로 시험할까요, 먼저 별도로 위치를 확인할까요?"
    final_answer = "그대로 시험하고 이번 조건은 독립 시편 두 개로 하자."

    def respond(packet, _):
        if packet["operation"] == "classify_chat_request":
            initial = packet["message"] == FIRST
            return {"intent":"infer_experiment_route" if initial else "revise_route_draft",
                    "pending_id":None if initial else packet["pending_id"], "reason":"fixture selection"}
        if packet["operation"] == "infer_experiment_graph":
            return fixed_plan()
        if packet["request"] in (DISCUSS, "잘 모르겠어."):
            return {"kind":"clarify", "question":CHOICE if packet["request"] == DISCUSS else second_question,
                    "changes":[], "goals":[]}
        assert packet["request"] == final_answer and packet["answer_to"]["text"] == second_question
        pairs = packet["planning_brief"]["clarifications"]
        assert [(pair["question"], pair["answer"]) for pair in pairs] == [(CHOICE, "잘 모르겠어."), (second_question, final_answer)]
        return {"kind":"revise", "changes":[{"op":"protocol","field":"replicates","value":2}],
                "goals":[{"quote":"독립 시편 두 개", "changes":[0], "reason":"선택한 반복 수를 반영한다."}]}

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=respond) as live:
        current = pending((await live.post(FIRST)).json())
        original = current["request"]["draft"]
        for answer, question in ((DISCUSS, CHOICE), ("잘 모르겠어.", second_question)):
            response = (await live.post(answer, expected=current["pending_id"])).json()
            assert response["status"] == "route_edit_clarification" and response["message"] == question
            previous_id, current = current["pending_id"], pending(response)
            assert current["pending_id"] != previous_id and current["request"]["draft"] == original
        restored = reopen(monkeypatch, live.controller, live.session)
        assert restored._planning_pending_request() == current
        revised = (await live.post(final_answer, expected=current["pending_id"])).json()
        assert revised["ok"], revised.get("message")
        draft = pending(revised)["request"]["draft"]
        assert draft["inverse_design"]["proposed_protocol"]["replicates"] == 2
        assert draft["inverse_design"]["program"] == original["inverse_design"]["program"]
        assert "reviewed_digest" not in pending(revised)["request"]
