"""The registered author can express the operator's whole Gyroid workflow in one review.

The first three provider replies replay captured bytes. The follow-up reply is
handwritten to test the edit language and reviewer, not model planning ability.
"""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import pending
from tests.unit.test_operator_guided_build import branch, recorded_operator
from tests.unit.test_primary_planning_backend import planning_clients


REQUEST = (
    "현재 계획을 바꿔 줘. 과거 15건은 요약뿐이고 LHS 신규 시편부터 설계·제작해. 셀 6–9 mm, 벽 0.6–0.9 mm. "
    "제작 뒤 비전, 정상은 시험기, 위치 조정은 로봇, 영상 재확인은 비전이야. 로봇 뒤 기본은 비전이고 준비되면 시험기야. "
    "시험기에서 기본은 분석이고, 회수·비움은 로봇 또는 비전으로 보내. 비움 전용 신호를 일반 배치보다 먼저 판정하고 "
    "필요하면 비움 영상을 다시 확인해. 비움이 확인됐으면 분석. 분석→지식→BO→안전 검토, 계속이면 다음 설계, "
    "목표 도달과 오류는 따로 종료해. 기존 SEA 방법과 J/g 유지. 검토만 해.")
ITINERARY = ["idle", "design", "specimen", "vision", "equipment", "analysis", "knowledge", "bo", "guardian", "complete"]
REPLICATION = " 이번 계획은 조건당 독립시편 3개로 해. 과거 시험의 반복 수는 확인되지 않았어."
CONFIRM = "이 계획의 검토를 확인합니다."


def synthetic_revision(*, define_replicates=False):
    def route(source, *branches):
        return {"op":"outbound", "source":source, "routes":list(branches)}

    changes = [
        route("idle", branch("design", "Start with new LHS designs.", default=True)),
        route("specimen", branch("vision", "Inspect each fabricated part.", default=True)),
        route("vision",
              branch("analysis", "Clearance confirmed.", when="utm_clear_next_stage:analysis"),
              branch("vision", "Clearance needs another view.", when="utm_clear_next_stage:vision"),
              branch("manipulation", "Correct placement.", when="next_stage:manipulation"),
              branch("equipment", "Placement sufficient.", default=True),
              branch("vision", "Recheck placement.", when="next_stage:vision")),
        route("manipulation",
              branch("vision", "Verify post-test clearance.", when="utm_clear_next_stage:vision"),
              branch("vision", "Verify normal placement.", default=True),
              branch("equipment", "Ready for testing.", when="next_stage:equipment")),
        route("equipment",
              branch("manipulation", "Retrieve tested specimen.", when="utm_clear_next_stage:manipulation"),
              branch("vision", "Observe the cleared fixture.", when="utm_clear_next_stage:vision"),
              branch("analysis", "Analyze recorded compression.", default=True)),
        route("knowledge", branch("bo", "Use this trial's eligible observation.", default=True)),
        route("bo", branch("guardian", "Review candidate and stopping criteria.", default=True)),
        route("guardian",
              branch("design", "Continue with the next design.", when="guardian_decision:continue", default=True),
              branch("complete", "Goal reached.", when="guardian_decision:stop"),
              branch("error", "Stop on error.", when="guardian_decision:error")),
        {"op":"itinerary", "steps":[
            {"stage":"idle","purpose":"Select new LHS points within reviewed bounds."},
            2, 3, 5, 6, 7, {"stage":"knowledge","purpose":"Record current specimen evidence."},
            {"stage":"bo","purpose":"Update candidate from newly admitted observations."}, 8, 9]},
        {"op":"protocol","field":"sampling","value":"LHS with cell size 6–9 mm and wall 0.6–0.9 mm, then use new observations."},
        {"op":"protocol","field":"comparison","value":"Compare prospectively measured J/g at the reviewed geometries."},
        {"op":"protocol","field":"limitations","value":["15 historical results are an aggregate; numerical rows are unavailable."]},
    ]
    if define_replicates:
        changes.append({"op":"protocol", "field":"replicates", "value":3})
    return {"kind":"revise", "changes":changes}


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("define_replicates", [False, True], ids=["replication_unknown", "new_independent_triplicates"])
async def test_archived_gyroid_parent_accepts_full_synthetic_operator_contract(
        monkeypatch, tmp_path, planning_clients, define_replicates):
    fixture = Path(__file__).with_name("fixtures") / "gyroid_parent_responses.json"
    assert sha256(fixture.read_bytes()).hexdigest() == "d6374d3af31891a185190a58344ad32fc396abc37e75af5045f573b741f9b70e"
    archive = json.loads(fixture.read_bytes())
    request = REQUEST + (REPLICATION if define_replicates else "")
    changes = synthetic_revision(define_replicates=define_replicates)
    changes["goals"] = [
        {"quote":"LHS 신규 시편부터 설계·제작", "changes":[0,9], "reason":"새 실험점에서 설계와 표집을 시작한다."},
        {"quote":"비움 전용 신호를 일반 배치보다 먼저 판정", "changes":[1,2,3,4],
         "reason":"시편 검사부터 제거 확인까지 상태별 분기를 구분한다."},
        {"quote":"분석→지식→BO→안전 검토", "changes":[5,6,7,8], "reason":"검증된 측정에서 다음 후보와 종료를 결정한다."},
        {"quote":"기존 SEA 방법과 J/g 유지", "changes":[10], "reason":"원래 측정 방법과 단위로 비교한다."},
        {"quote":"과거 15건은 요약뿐", "changes":[11], "reason":"새로운 학습 데이터와 연구 요약을 구분한다."},
    ]
    if define_replicates:
        changes["goals"].append({"quote":"조건당 독립시편 3개", "changes":[12], "reason":"제안한 독립 반복 수를 명시한다."})

    def reply(packet, count):
        if count <= 3:
            archived = archive["archived_replies"][count-1]
            assert packet["operation"] == archived["operation"]
            assert sha256(archived["text"].encode()).hexdigest() == archived["content_sha256"]
            return archived["text"]
        if count == 4:
            assert packet["operation"] == "classify_chat_request" and packet["message"] == request
            return {"intent":"revise_route_draft", "pending_id":packet["pending_id"], "reason":"Synthetic scoped edit."}
        if count == 6:
            assert not define_replicates and packet["operation"] == "classify_chat_request" and packet["message"] == CONFIRM
            return {"intent":"confirm_pending", "pending_id":packet["pending_id"], "reason":"Synthetic confirmation attempt."}
        assert count == 5 and packet["operation"] == "revise_experiment_graph" and packet["request"] == request
        assert fingerprint(packet["previous"]) == archive["effective_response_digest"]
        assert packet["goal_link_version"] == 1 and packet["answer_to"]["text"] == packet["previous"]["summary"]
        assert not {"reference_graph", "editor_palette", "expected_edges", "stage_dispatch", "catalog"} & packet.keys()
        return changes

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=reply) as live:
        parent = pending((await live.post(archive["request"])).json())
        original = parent["request"]["draft"]
        assert original["revision"] == 1 and original["inverse_design"]["response_digest"] == archive["effective_response_digest"]
        assert original["protocol_holds"]
        assert original["inverse_design"]["proposed_protocol"].get("replicates") is None
        item = pending((await live.post(request, expected=parent["pending_id"])).json())
        reviewed = item["request"]
        draft = reviewed["draft"]
        assert len(live.packets) == 5 and "reviewed_digest" not in reviewed
        assert draft["revision"] == 2 and draft["parent_digest"] == original["digest"]
        holds = draft.get("protocol_holds", [])
        if define_replicates:
            assert not holds
        else:
            assert len(holds) == 1 and "반복" in holds[0], holds
        source = draft["inverse_design"]
        assert json.loads(source["operator_edit"]["provider_text"]) == changes
        assert source["operator_edit"]["answer_digest"] == fingerprint(request)
        assert source["sampling_evidence"]["supplied_observation_rows"] == 0
        assert source["sampling_evidence"]["initial_observations"] == "new"
        assert source["proposed_protocol"]["endpoints"] == original["inverse_design"]["proposed_protocol"]["endpoints"]
        assert source["proposed_protocol"].get("replicates") == (3 if define_replicates else None)
        doc = (await live.editor(draft["digest"])).json()
        assert doc["compilation_status"] == "compiled"
        assert doc["scientific_review"]["status"] == ("revised" if define_replicates else "held")
        if not define_replicates:
            assert all(hold in doc["scientific_review"]["findings"] for hold in holds)
            rejected = (await live.post(CONFIRM, expected=item["pending_id"])).json()
            assert not rejected["ok"] and live.controller._planning_pending_request() == item
        graph = doc["authored_graph"]
        assert graph["compiler"] == "langgraph.StateGraph" and graph["execution_enabled"] is False
        assert graph["itinerary"] == ITINERARY and len(graph["edges"]) == 20
        assert len([e for e in graph["edges"] if e.get("default_route")]) == 10
        assert len([e for e in graph["edges"] if e.get("when")]) == 11
        for change in changes["changes"]:
            if change["op"] != "outbound":
                continue
            expected = [(e["target"],e.get("when"),e["default_route"]) for e in change["routes"]]
            actual = [(e["target"],e.get("when"),e["default_route"]) for e in graph["edges"] if e["source"] == change["source"]]
            assert actual == expected
        for source, target in (("design","specimen"), ("analysis","knowledge")):
            expected = [a for a in original["inverse_design"]["program"]["actions"] if a.get("source") == source]
            assert len(expected) == 1 and expected[0]["target"] == target
            assert [a for a in doc["actions"] if a.get("source") == source] == expected
