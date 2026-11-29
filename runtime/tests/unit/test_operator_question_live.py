"""Exercise question-only handoff against Live's ordinary provider, review, and recovery edges."""
from copy import deepcopy
from hashlib import sha256
import json

import httpx
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import FIRST, recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients
from tests.unit.test_review_repair import CORRECTED, EDIT, REJECTED


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
QUESTION = "재확인 결과가 불확실하면 사람이 검토할 때까지 보류할까요?"
ANSWER = "불확실하면 보류하고 종류별 독립 시편 두 개로 검토해 주세요."
FOLLOW_UP = "다음 검토를 누가 맡을지 지정해 주세요."
CANCEL = "이번 초안을 닫아 주세요."
CONFIRM = "계획 검토를 확인할게요."


def scripted_reply(outcome):
    def reply(packet, count):
        op = packet["operation"]
        if op == "classify_chat_request":
            intent = {FIRST: "infer_experiment_route", EDIT: "revise_route_draft", ANSWER: "revise_route_draft",
                      CANCEL: "discard_route_draft", CONFIRM: "confirm_pending"}[packet["message"]]
            scoped = intent in {"revise_route_draft", "confirm_pending"}
            return {"intent": intent, "pending_id": packet["pending_id"] if scoped else None, "reason": "Recorded intent."}
        if op == "infer_experiment_graph":
            return fixed_plan()
        if op == "revise_experiment_graph":
            if packet["request"] == ANSWER:
                assert packet["answer_to"] == {"kind": "clarification", "text": QUESTION}
                assert packet["planning_brief"]["clarifications"][-1] == {
                    "requested_change": EDIT, "question": QUESTION, "answer": ANSWER}
                assert not {"repair", "question_evidence", "proposed_delta"} & packet.keys()
                return {"kind": "clarify", "question": FOLLOW_UP, "changes": [], "goals": []}
            assert packet["request"] == EDIT
            return REJECTED
        assert op == "repair_experiment_graph_revision" and count == 5
        if outcome == "lost":
            raise httpx.ReadTimeout("An external reply could not be verified.")
        mixed = {**deepcopy(CORRECTED), "question": QUESTION}
        if outcome == "duplicate":
            return json.dumps(mixed, ensure_ascii=False).replace('"question":', '"question":"Other?", "question":')
        if outcome == "foreign_quote":
            mixed["groups"][0]["quote"] = "This sentence is not in the request."
        return mixed
    return reply


async def test_live_holds_every_edit_and_reopens_question_for_its_original_scope(
        monkeypatch, tmp_path, planning_clients):
    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=scripted_reply("ok")) as live:
        original = pending((await live.post(FIRST)).json())
        parent = original["request"]["draft"]
        response = (await live.post(EDIT, expected=original["pending_id"])).json()
        current = pending(response)
        assert response["status"] == "route_edit_clarification" and response["message"] == QUESTION
        assert current["request"]["draft"] == parent and current["pending_id"] != original["pending_id"]
        assert set(current["request"]) == {"draft", "edit_question"}
        question = current["request"]["edit_question"]
        assert (question["parent_digest"], question["requested_change"], question["question"]) == (parent["digest"], EDIT, QUESTION)
        ref = question["question_evidence"]
        assert set(ref) == {"disposition", "receipt_digest", "provider_text_sha256", "response_id"}
        assert ref["disposition"] == "question_only" and ref["response_id"] == "fixture-5"
        evidence_path = live.controller._planning_transcript_path().parent / "operator_review_receipts" / (ref["receipt_digest"] + ".json")
        evidence = json.loads(evidence_path.read_bytes())
        assert fingerprint(evidence) == ref["receipt_digest"]
        assert sha256(evidence["provider_text"].encode()).hexdigest() == ref["provider_text_sha256"]
        assert json.loads(evidence["provider_text"]) == {**CORRECTED, "question": QUESTION}
        assert json.loads(evidence["initial_rejection"]["initial_provider_text"]) == REJECTED
        assert evidence["session_id"] == live.session and evidence["parent_digest"] == parent["digest"]

        restored = reopen(monkeypatch, live.controller, live.session)
        assert restored._planning_pending_request() == current
        view = (await live.editor(parent["digest"])).json()
        assert view["draft_digest"] == parent["digest"] and view["authored_graph"]["execution_enabled"] is False
        stale = (await live.post(ANSWER, expected=original["pending_id"])).json()
        assert not stale["ok"] and len(live.packets) == 5
        rejected = (await live.post(CONFIRM, expected=current["pending_id"])).json()
        assert not rejected["ok"] and restored._planning_pending_request() == current
        following = (await live.post(ANSWER, expected=current["pending_id"])).json()
        item = pending(following)
        assert following["status"] == "route_edit_clarification" and following["message"] == FOLLOW_UP
        assert item["request"]["draft"] == parent
        assert live.packets[-1]["base"]["parent_digest"] == parent["digest"]
        assert item["request"]["edit_question"]["prior_answers"][-1]["question"] == QUESTION
        closed = (await live.post(CANCEL, expected=item["pending_id"])).json()
        assert closed["ok"] and closed["status"] == "route_design_closed"
        packet_count = len(live.packets)
        late = (await live.post(ANSWER, expected=item["pending_id"])).json()
        assert not late["ok"] and len(live.packets) == packet_count and restored._planning_pending_request() is None
        assert not restored._state.run_metadata.get("runtime_approvals") and not restored._run_task


@pytest.mark.parametrize("outcome", ["lost", "duplicate", "foreign_quote"])
async def test_invalid_or_unconfirmed_delivery_cannot_open_an_operator_question(
        monkeypatch, tmp_path, planning_clients, outcome):
    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=scripted_reply(outcome)) as live:
        original = pending((await live.post(FIRST)).json())
        response = (await live.post(EDIT, expected=original["pending_id"])).json()
        assert not response["ok"] and response.get("status") != "route_edit_clarification"
        assert len(live.packets) == 5 and live.controller._planning_pending_request() == original
        assert not (live.controller._planning_transcript_path().parent / "operator_review_receipts").exists()


async def test_changed_question_receipt_blocks_answer_before_authoring(monkeypatch, tmp_path, planning_clients):
    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=scripted_reply("ok")) as live:
        original = pending((await live.post(FIRST)).json())
        current = pending((await live.post(EDIT, expected=original["pending_id"])).json())
        question = current["request"]["edit_question"]
        ref = question["question_evidence"]
        path = live.controller._planning_transcript_path().parent / "operator_review_receipts" / (ref["receipt_digest"] + ".json")
        record = json.loads(path.read_bytes())
        path.write_text(json.dumps({**record, "question": "A different question?"}), encoding="utf-8")
        restored = reopen(monkeypatch, live.controller, live.session)
        ans = (await live.post(ANSWER, expected=current["pending_id"])).json()
        assert not ans["ok"] and "question no longer belongs" in ans["message"]
        assert live.packets[-1]["operation"] == "classify_chat_request" and len(live.packets) == 6
        assert restored._planning_pending_request() == current and not restored._state.run_metadata.get("runtime_approvals")
