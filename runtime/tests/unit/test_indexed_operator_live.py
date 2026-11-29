"""Verify scope-bound, indexed edit attributions through Live, its provider and the native IDE."""
import json

import pytest

from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import FIRST, recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients
from tests.unit.test_review_repair import EDIT, REJECTED


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
QUESTION = "반복 횟수와 샘플링 방법을 어떻게 지정할까요?"
ANSWER = "시편 세 개를 각각 측정해. 시편 세 개를 각각 측정해. 검토할 때 단회 시험 한계를 수정해."


@pytest.mark.parametrize("outcome", ["reviewed", "unknown_id", "mixed_question"])
async def test_answer_correction_uses_exact_indexed_evidence(monkeypatch, tmp_path, planning_clients, outcome):
    def reply(packet, count):
        op = packet["operation"]
        if op == "classify_chat_request":
            edit = packet["message"] != FIRST
            return {"intent":"revise_route_draft" if edit else "infer_experiment_route", "reason":"Recorded intent.",
                    "pending_id":packet["pending_id"] if edit else None}
        if op == "infer_experiment_graph":
            return fixed_plan()
        if op == "revise_experiment_graph":
            if packet["request"] == EDIT:
                return {"kind":"clarify","question":QUESTION,"goals":[],"changes":[]}
            assert packet["answer_to"] == {"kind":"clarification","text":QUESTION} and packet["request"] == ANSWER
            return REJECTED
        assert count == 7 and op == "repair_experiment_graph_revision"
        assert packet["repair_format"] == "source_indexed.v2"
        evidence = packet["operator_evidence"]
        assert [a["id"] for a in evidence] == [0,1,2]
        assert all(ANSWER[a["start"]:a["end"]] == a["quote"] for a in evidence)
        assert evidence[0]["quote"] == evidence[1]["quote"]
        group = {"evidence":[0,1] if outcome != "unknown_id" else [999], "reason":"독립 시편을 사용한다.",
                 "changes":[{"op":"protocol","field":"replicates","value":3}]}
        # The walk reuses the existing node identities and operation positions; a visit's purpose is newly authored.
        visits = list(range(len(packet["previous"]["steps"])))
        pos = next(i for i,s in enumerate(packet["previous"]["steps"]) if s["stage"]=="equipment")
        visits[pos] = {**packet["previous"]["steps"][pos], "purpose":"각 시편을 독립 측정한다."}
        candidate = {"kind":"revise", "groups":[group],
                     "itinerary":{"evidence":[1,2],"reason":"각 시편에 같은 측정 단계를 적용한다.","steps":visits},
                     "outbound":{}}
        if outcome == "mixed_question":
            candidate["question"] = "각 시편의 제조 로트는 같은가요?"
        return candidate

    async with recorded_operator(monkeypatch,tmp_path,planning_clients,"vllm",scripted_reply=reply) as live:
        initial = pending((await live.post(FIRST)).json())
        asked = pending((await live.post(EDIT,expected=initial["pending_id"])).json())
        original = initial["request"]["draft"]
        body = (await live.post(ANSWER,expected=asked["pending_id"])).json()
        assert len(live.packets)==7
        if outcome=="unknown_id":
            assert not body["ok"] and live.controller._planning_pending_request()==asked
            return
        current = pending(body)
        draft = current["request"]["draft"]
        if outcome=="mixed_question":
            assert body["status"]=="route_edit_clarification" and draft==original
            assert current["request"]["edit_question"]["question_evidence"]["disposition"]=="question_only"
            return
        rec = draft["inverse_design"]["operator_edit"]
        assert rec["correction"]["format"]=="source_indexed.v2"
        assert rec["parent_digest"]==original["digest"] and rec["answer_to"]["text"]==QUESTION
        assert draft["inverse_design"]["operator_request"]==ANSWER
        assert [v["op"] for v in rec["operations"]]==["protocol","itinerary"]
        goals = {g["evidence_id"]:g for g in rec["goals"]}
        assert [goals[i]["changes"] for i in range(3)]==[[0],[0,1],[1]]
        assert goals[0]["quote"]==goals[1]["quote"] and goals[0]["start"]!=goals[1]["start"]
        assert all(ANSWER[g["start"]:g["end"]]==g["quote"] for g in goals.values())
        assert json.loads(rec["provider_text"])["itinerary"]["evidence"]==[1,2] and "reviewed_digest" not in current["request"]
        assert reopen(monkeypatch,live.controller,live.session)._planning_pending_request()==current
        native = (await live.editor(draft["digest"])).json()
        assert native["operator_revision"]["goals"]==rec["goals"]
        assert not native["authored_graph"]["execution_enabled"]
