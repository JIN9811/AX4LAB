"""A recorded author supplies a missing observation branch on the normal Live review path."""
import json

import httpx
import pytest

from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import FIRST, recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients
from orchestrator.approval_binding import fingerprint


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
REQUEST = "사진 판독이 불확실하면 측정 전에 같은 시편의 사진을 다시 확인해 줘."
VISION = {"stage": "vision", "purpose": "측정 전 쿠폰 사진을 판독한다."}
RECHECK = {"stage": "vision", "purpose": "같은 시편 사진을 재검토하고 재확인 결과를 기록한다."}
VISITS = [0, 1, RECHECK, 2, 3, 4, 5]
CHANGE = {"op": "itinerary", "steps": VISITS}
DEFAULT_REASON = "확인된 시편의 측정 순서로 넘어간다."
SHARED_REASON = "불확실한 이미지의 재확인을 별도로 포함한다."


def first_plan():
    plan = fixed_plan()
    plan["steps"].insert(1, dict(VISION))
    actions = plan["graph_edit"]["actions"]
    actions.insert(0, {"op":"add_node", **VISION})
    entry = next(a for a in actions if a.get("source") == "idle")
    entry["target"] = "vision"
    actions.append({"op":"connect", "source":"vision", "target":"equipment", "reason":DEFAULT_REASON})
    return plan


QUESTION = "사진의 밝기가 어느 범위이면 재확인할 수 있나요?"
ANSWER = "교정 시편의 최소 밝기 이상에서만 다시 판독해 줘."


def corrected(*, invalid=False):
    return {"kind":"revise", "handoffs":{"visit_1":{
        "action":"insert_condition", "when":"observation_only" if invalid else "next_stage:vision",
        "priority":0, "evidence":[0], "reason":SHARED_REASON}}}


@pytest.mark.parametrize("outcome", ["accepted", "ineligible", "timeout", "invalid", "partial", "stale", "question"])
async def test_one_unused_canvas_correction(monkeypatch, tmp_path, planning_clients, outcome):
    def reply(packet, count):
        op = packet["operation"]
        if op == "classify_chat_request":
            return {"intent":"infer_experiment_route" if count == 1 else "revise_route_draft",
                    "pending_id":None if count == 1 else packet["pending_id"], "reason":"Recorded request."}
        if op == "infer_experiment_graph":
            return first_plan()
        if op == "revise_experiment_graph":
            if packet["request"] == ANSWER:
                assert packet["answer_to"] == {"kind":"clarification","text":QUESTION}
                assert packet["planning_brief"]["clarifications"][-1] == {
                    "requested_change":REQUEST,"question":QUESTION,"answer":ANSWER}
                return {"kind":"clarify","question":"교정 시편의 단위를 알려 주세요.","goals":[],"changes":[]}
            return {"kind":"revise", "changes":[CHANGE], "goals":[] if outcome == "ineligible" else
                    [{"quote":REQUEST, "reason":SHARED_REASON, "changes":[0]}]}
        assert count == 5 and op == "repair_experiment_graph_revision"
        assert packet["request"] == REQUEST
        if outcome == "ineligible":
            assert packet["base"]["parent_digest"] == original["digest"]
            assert packet["repair_format"] == "source_keyed.v1"
            assert packet["repair"]["itinerary_scope"]["itinerary_digest"] == fingerprint(CHANGE)
            return {"kind":"revise","groups":[{"quote":REQUEST,"reason":SHARED_REASON,
                    "changes":[{"op":"retain_itinerary"}]}],"outbound":{}}
        assert packet["repair_format"] == "canvas_handoffs.v2"
        assert packet["prior"]["parent_digest"] == original["digest"]
        assert packet["prior"]["initial_packet_digest"] == fingerprint(live.packets[3])
        assert packet["operator_evidence"][0]["quote"] == REQUEST
        assert not {"expected_edges", "reference_graph", "stage_dispatch"} & packet.keys()
        assert list(packet["handoffs"]) == ["visit_1"]
        if outcome == "partial":
            return {"kind":"revise","handoffs":{}}
        if outcome == "question":
            return {"kind":"clarify","visit":"visit_1","missing":"measurement_limit","question":QUESTION}
        if outcome == "timeout":
            raise httpx.ReadTimeout("No confirmed model response.")
        if outcome == "stale":
            live.controller._state.safe_stop_requested = True
        return corrected(invalid=outcome == "invalid")

    async with recorded_operator(monkeypatch,tmp_path,planning_clients,"vllm",scripted_reply=reply) as live:
        first = pending((await live.post(FIRST)).json())
        original = first["request"]["draft"]
        assert (await live.editor(original["digest"])).json()["compilation_status"] == "compiled"
        response = await live.post(REQUEST,expected=first["pending_id"])
        response.raise_for_status()
        res = response.json()
        assert [p["operation"] for p in live.packets] == [
            "classify_chat_request","infer_experiment_graph","classify_chat_request","revise_experiment_graph",
            "repair_experiment_graph_revision",
        ]
        if outcome in ("stale", "ineligible"):
            assert not res["ok"] and live.controller._planning_pending_request() == first
            if outcome == "ineligible":
                assert "did not compile" in res["message"]
                assert reopen(monkeypatch,live.controller,live.session)._planning_pending_request() == first
                assert (await live.editor(original["digest"])).json()["compilation_status"] == "compiled"
            return
        current = pending(res)
        assert "reviewed_digest" not in current["request"] and current["pending_id"] != first["pending_id"]
        draft = current["request"]["draft"]
        assert draft["parent_digest"] == original["digest"] and draft["revision"] == 2
        review = draft["inverse_design"]
        edit = review["operator_edit"]
        assert [s["stage"] for s in review["proposed_itinerary"]] == [
            "idle","vision","vision","equipment","analysis","guardian","complete",
        ]
        assert reopen(monkeypatch,live.controller,live.session)._planning_pending_request() == current
        native = (await live.editor(draft["digest"])).json()
        assert native["actions"] == review["program"]["actions"]
        if outcome != "accepted":
            assert native["compilation_status"] == "held" and not native["uncompiled_graph"]["execution_enabled"]
            assert any("vision" in msg and "edge" in msg for msg in draft["protocol_holds"])
            assert not any(a.get("source") == a.get("target") == "vision" for a in native["actions"])
            if outcome == "question":
                assert res["status"] == "route_edit_clarification" and res["message"] == QUESTION
                held = current["request"]["edit_question"]
                assert held["parent_digest"] == draft["digest"] and held["question"] == QUESTION
                published = native["operator_revision"]["canvas_completion"]
                assert published["status"] == "clarification" and published["missing"] == "measurement_limit"
                assert held["canvas_receipt"] == published["response_sha256"]
                stale = (await live.post(ANSWER, expected=first["pending_id"])).json()
                assert not stale["ok"] and len(live.packets) == 5
                reply = pending((await live.post(ANSWER,expected=current["pending_id"])).json())
                assert live.packets[-1]["base"]["parent_digest"] == draft["digest"]
                assert reply["request"]["draft"] == draft and len(live.packets) == 7
            else:
                assert edit["canvas_completion"]["status"] == {"invalid":"invalid", "partial":"invalid", "timeout":"unconfirmed"}[outcome]
            return
        assert native["compilation_status"] == "compiled" and native["scientific_review"]["status"] != "held"
        assert not native["authored_graph"]["execution_enabled"]
        routes = [a for a in native["actions"] if a.get("source") == "vision"]
        assert [(a["target"], a.get("when")) for a in routes] == [("vision","next_stage:vision"),("equipment",None)]
        assert json.loads(edit["provider_text"])["changes"] == [CHANGE]
        completion = edit["canvas_completion"]
        assert json.loads(completion["provider_text"]) == corrected()
        assert completion["delivery"]["response_id"] != edit["delivery"]["response_id"]
        display = native["operator_revision"]["canvas_completion"]
        assert display["format"] == "canvas_handoffs.v2"
        assert [(h["action"], h["when"], h["priority"]) for h in display["handoffs"]] == [
            ("insert_condition","next_stage:vision",0)]
        assert display["goals"][0]["quote"] == REQUEST
        assert not native.get("stale") and "provider_text" not in json.dumps(native["operator_revision"])
