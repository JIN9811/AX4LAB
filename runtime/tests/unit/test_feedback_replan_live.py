"""Recorded author choices through the normal Live route and restored native IDE."""
import json
from pathlib import Path

import pytest

from tests.unit.test_authored_study_measurement import authored
from tests.unit.test_inverse_live import REQUESTS, pending, reopen
from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
FOLLOWUP = ("첫 조건부터 시편을 설계해. 측정 결과가 기록된 다음에만 다음 조건 하나를 제안해. "
            "계속 승인이 없거나 영상이 누락되면 보류하고, 이전 배치 사진보다 이번 회수 확인을 우선해.")
SEED_WALK = [0, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 13, 14]
CYCLE = [9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8, 9]


def feedback_answer():
    return {
        "kind": "revise",
        "walk": {"steps": SEED_WALK, "follow_walk": ["idle", "knowledge"], "evidence": [0],
                 "reason": "Design the seed before proposing a measured improvement."},
        "cycle": {"visits": CYCLE, "observation": "bo_observation.v1", "consumer": 11, "evidence": [1],
                  "reason": "Use the same measurement in the proposal before the next explicit decision."},
        "sources": {
            "guardian": {"order": [2, 0, 1], "drop": [], "fallback": 0, "evidence": [2],
                         "reason": "Unknown decisions cannot authorize the next fabrication."},
            "vision": {"order": [2, {"target": "vision", "when": "utm_clear_next_stage:vision"}, 3, 1, 0],
                       "drop": [], "fallback": 0, "evidence": [2],
                       "phase": {"visit": 8, "when": "utm_clear_next_stage:analysis"},
                       "reason": "Stop on error, then prefer the current clearance signal over placement."},
        },
    }


@pytest.mark.parametrize(("case", "provider"), [
    pytest.param("accepted", "vllm", id="accepted"),
    pytest.param("accepted", "openai", id="accepted-openai"),
    pytest.param("wrong_observation", "vllm", id="wrong_observation"),
])
async def test_feedback_contract_through_live_and_restored_native_ide(monkeypatch, tmp_path, planning_clients, case, provider):
    saved = json.loads((Path(__file__).parent / "fixtures/r4_scoped_repair.json").read_bytes())
    answer = feedback_answer()
    if case == "wrong_observation":
        answer["cycle"]["observation"] = "unregistered_measurement"

    def reply(packet, count):
        operation = packet["operation"]
        if operation == "classify_chat_request":
            result = {"intent": "infer_experiment_route" if count == 1 else "revise_route_draft",
                      "pending_id": packet["pending_id"], "reason": "Recorded planning intent."}
            if packet["message"] == FOLLOWUP:
                result["edit_contract"] = "feedback_cycle.v1"
            return result
        if operation == "infer_experiment_graph":
            return authored()
        if operation == "revise_experiment_graph":
            assert packet["request"] == saved["request"]
            return saved["primary"]
        if operation == "repair_experiment_graph_revision":
            assert count == 5
            earlier = json.loads(saved["correction"])
            earlier["groups"][1]["changes"] = [{"op": "retain_itinerary"}]
            return earlier
        assert operation == "replan_experiment_feedback" and count == 7
        assert packet["base"]["parent_digest"] == parent["digest"] and packet["request"] == FOLLOWUP
        assert packet["format"] == "feedback_cycle.v1" and packet["previous"]["steps"] == parent_steps
        return answer

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, provider, scripted_reply=reply) as live:
        first = pending((await live.post(REQUESTS["gyroid"])).json())
        current = pending((await live.post(saved["request"], expected=first["pending_id"])).json())
        parent = current["request"]["draft"]
        parent_steps = parent["inverse_design"]["proposed_itinerary"]
        assert len(parent_steps) == 15
        actual = await live.post(FOLLOWUP, expected=current["pending_id"])
        actual.raise_for_status()
        assert [p["operation"] for p in live.packets[-2:]] == ["classify_chat_request", "replan_experiment_feedback"]
        if case == "wrong_observation":
            assert not actual.json()["ok"] and live.controller._planning_pending_request() == current
            reopen(monkeypatch, live.controller, live.session)
            assert (await live.editor(parent["digest"])).json()["draft_digest"] == parent["digest"]
            return
        updated = pending(actual.json())
        draft = updated["request"]["draft"]
        assert draft["parent_digest"] == parent["digest"] and draft["digest"] != parent["digest"]
        assert draft["inverse_design"]["operator_edit"]["delivery"]["provider"] == provider
        assert "reviewed_digest" not in updated["request"]
        result = await live.editor(draft["digest"])
        result.raise_for_status()
        view = result.json()
        assert view["compilation_status"] == "compiled" and view["authored_graph"]["execution_enabled"] is False
        science = view["scientific_review"]
        assert (science["status"], science["findings"]) == ("revised", []), science
        assert view["authored_graph"]["itinerary"] == [parent_steps[i]["stage"] for i in SEED_WALK]
        projection = view["operator_revision"]["feedback_replan"]
        assert projection["format"] == "feedback_cycle.v1"
        assert projection["cycle"]["stages"] == [view["authored_graph"]["itinerary"][i] for i in CYCLE]
        assert projection["cycle"]["observation"] == "bo_observation.v1"
        assert projection["cycle"]["stages"][0] == projection["cycle"]["stages"][-1] == "analysis"
        assert view["authored_graph"]["itinerary"][projection["cycle"]["consumer"]] == "bo"
        handoff, = projection["handoffs"]
        assert (handoff["source_visit"], handoff["target_visit"], handoff["source"], handoff["target"], handoff["when"]) == (
            8, 9, "vision", "analysis", "utm_clear_next_stage:analysis")
        vision = [(edge["when"], edge["target"]) for edge in view["authored_graph"]["edges"] if edge["source"] == "vision"]
        assert vision[:3] == [
            ("next_stage:error", "error"), ("utm_clear_next_stage:vision", "vision"), ("utm_clear_next_stage:analysis", "analysis")]
        assert view["actions"] == draft["inverse_design"]["program"]["actions"]
        assert (await live.editor(parent["digest"])).status_code == 409
        reopen(monkeypatch, live.controller, live.session)
        assert (await live.editor(draft["digest"])).json() == view
