"""Exercise a definitive editor rejection through the normal idle Live provider boundary."""
from copy import deepcopy
import json

import httpx
import pytest

from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import FIRST, recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
EDIT = "같은 쿠폰에서 종류별 독립 시편 두 개를 측정하고 단회 시험 한계를 고쳐 줘."
CHANGES = [{"op": "protocol", "field": "replicates", "value": 2},
           {"op": "protocol", "field": "sampling", "value": "종류별 독립 시편 두 개를 각각 측정한다."},
           {"op": "protocol", "field": "limitations", "value": ["두 개 독립 시편을 비교한다."]}]
REJECTED = {"kind": "revise", "changes": CHANGES, "goals": []}
CORRECTED = {"kind": "revise", "groups": [
    {"quote": "종류별 독립 시편 두 개", "reason": "종류별 독립 반복 수와 표집을 지정한다.", "changes": CHANGES[:2]},
    {"quote": "단회 시험 한계를 고쳐", "reason": "두 시편의 비교 한계를 명시한다.", "changes": CHANGES[2:]},
], "outbound": {}}


@pytest.mark.parametrize("outcome", ["accepted", "source_keyed", "duplicate_source", "evidence_as_predicate",
                                      "compiler_hold", "protocol_hold", "invalid_second",
                                      "lost_first", "lost_second", "stale"])
async def test_repair_is_bound_to_one_verified_local_rejection(monkeypatch, tmp_path, planning_clients, outcome):
    def reply(packet, count):
        if count in (1, 3):
            return {"intent": "infer_experiment_route" if count == 1 else "revise_route_draft",
                    "reason": "Recorded operator intent.", "pending_id": None if count == 1 else packet["pending_id"]}
        if count == 2:
            return fixed_plan()
        if count == 6:
            assert outcome in {"compiler_hold", "protocol_hold"} and packet["operation"] == "classify_chat_request"
            return {"intent": "confirm_pending", "pending_id": packet["pending_id"], "reason": "Review this exact draft."}
        if count == 4:
            assert packet["operation"] == "revise_experiment_graph"
            if outcome == "lost_first":
                raise httpx.ReadTimeout("No terminal provider reply.")
            if outcome == "stale":
                live.controller._state.safe_stop_requested = True
            return REJECTED
        assert count == 5 and packet["operation"] == "repair_experiment_graph_revision"
        assert packet["repair_format"] == "source_keyed.v1"
        left = live.packets[3]
        assert packet["request"] == EDIT and packet["previous"] == left["previous"] and packet["base"] == left["base"]
        rejected = packet["repair"]
        assert rejected["initial_packet_digest"] == fingerprint(left)
        assert rejected["proposed_delta"] == REJECTED
        assert any(issue["code"] == "uncovered_edits" for issue in rejected["findings"])
        assert not {"reference_graph", "expected_edges", "catalog"} & packet.keys()
        if outcome == "lost_second":
            raise httpx.ReadTimeout("Correction outcome unknown.")
        if outcome == "invalid_second":
            return {"kind":"revise", "groups":[{"quote":"없는 말", "reason":"unknown source", "changes":CHANGES}], "outbound":{}}
        if outcome in {"source_keyed", "duplicate_source", "evidence_as_predicate"}:
            answer = deepcopy(CORRECTED)
            answer["groups"][0]["reason"] = (
                "Measure the specified number of independent specimens per material and keep the sampling "
                "protocol consistent with the stated replicate count.")
            slot = {"quote":"종류별 독립 시편 두 개",
                    "reason":"Preserve separate records for both specimen measurements and hand off their original curves for comparable analysis.",
                    "routes":[{"target":"analysis", "when":None, "default_route":True, "reason":"두 시편의 측정 기록을 비교한다."}]}
            answer["outbound"]["equipment"] = slot
            if outcome == "duplicate_source":
                encoded = json.dumps(answer)
                return encoded.replace('"outbound": {', '"outbound": {"equipment":' + json.dumps(slot) + ",", 1)
            if outcome == "evidence_as_predicate":
                slot["routes"][0]["when"] = "result_file"
            return answer
        if outcome in {"compiler_hold", "protocol_hold"}:
            answer = deepcopy(CORRECTED)
            if outcome == "compiler_hold":
                answer["outbound"]["analysis"] = {"quote":"단회 시험 한계를 고쳐", "reason":"분석 후 경로 검토.", "routes":[]}
            else:
                answer["groups"][0]["changes"][0]["value"] = None
            return answer
        return CORRECTED

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=reply) as live:
        original = pending((await live.post(FIRST)).json())
        saved = deepcopy(original)
        response = (await live.post(EDIT, expected=original["pending_id"])).json()
        assert len(live.packets) == (4 if outcome in {"lost_first", "stale"} else 5)
        if outcome in {"invalid_second", "duplicate_source", "evidence_as_predicate", "lost_first", "lost_second", "stale"}:
            assert not response["ok"] and live.controller._planning_pending_request() == saved
            if outcome in {"invalid_second", "lost_second"}:
                assert "Initial findings" in response["message"]
            return

        current = pending(response)
        draft = current["request"]["draft"]
        assert draft["parent_digest"] == original["request"]["draft"]["digest"] and "reviewed_digest" not in current["request"]
        edit = draft["inverse_design"]["operator_edit"]
        trace = edit["correction"]
        if outcome in {"compiler_hold", "protocol_hold"}:
            assert draft["protocol_holds"] and trace["initial_provider_text"]
            editor = (await live.editor(draft["digest"])).json()
            assert editor["scientific_review"]["status"] == "held"
            assert editor["actions"] == draft["inverse_design"]["program"]["actions"]
            if outcome == "compiler_hold":
                assert editor["compilation_status"] == "held" and "authored_graph" not in editor
                assert editor["uncompiled_graph"]["execution_enabled"] is False
            else:
                assert editor["compilation_status"] == "compiled" and editor["authored_graph"]["execution_enabled"] is False
            denied = (await live.post("이 계획의 검토를 확인합니다.", expected=current["pending_id"])).json()
            assert not denied["ok"] and live.controller._planning_pending_request() == current
            return
        raw = json.loads(edit["provider_text"])
        assert trace["format"] == "source_keyed.v1" and json.loads(trace["initial_provider_text"]) == REJECTED
        assert trace["initial_provider_json_digest"] == fingerprint(REJECTED) and edit["provider_json_digest"] == fingerprint(raw)
        assert trace["initial_delivery"]["response_id"] != edit["delivery"]["response_id"]
        if outcome == "source_keyed":
            slot = raw["outbound"]["equipment"]
            outbound = {"op":"outbound", "source":"equipment", "routes":slot["routes"]}
            assert edit["operations"] == [*CHANGES, outbound]
            assert [g["changes"] for g in edit["goals"]] == [[0, 1, 3], [2]]
            assert edit["goals"][0]["reason"] == raw["groups"][0]["reason"] + "\n" + slot["reason"]
            assert len(edit["goals"][0]["reason"]) > 160
        else:
            assert raw == CORRECTED and edit["operations"] == CHANGES
            assert [g["changes"] for g in edit["goals"]] == [[0, 1], [2]]
        assert reopen(monkeypatch, live.controller, live.session)._planning_pending_request() == current
        editor = (await live.editor(draft["digest"])).json()
        assert editor["compilation_status"] == "compiled" and editor["authored_graph"]["execution_enabled"] is False
        assert editor["operator_revision"]["correction"]["initial_findings"] == trace["findings"]
        assert editor["operator_revision"]["goals"] == edit["goals"]
        assert "provider_text" not in json.dumps(editor["operator_revision"])


async def test_previous_grouped_provider_text_remains_readable_under_its_original_format():
    from agents.core.orchestrator.operator_revision import canonical_edits, read_operator_document

    historical = {"kind": "revise", "groups": [{"quote": "종류별", "reason": "시편 검토",
        "changes": [{"op": "outbound", "source": "equipment", "routes": []}]}]}
    raw = read_operator_document(json.dumps(historical))
    old = canonical_edits(raw, grouped=True)
    assert old["changes"] == historical["groups"][0]["changes"] and old["goals"][0]["changes"] == [0]
    with pytest.raises(ValueError):
        canonical_edits(raw, grouped=True, repair_format="source_keyed.v1")
    with pytest.raises(ValueError, match="Duplicate field"):
        read_operator_document('{"kind":"revise","groups":[],"outbound":{"vision":{},"vision":{}}}')
