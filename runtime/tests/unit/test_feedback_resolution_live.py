"""Review a new operator explanation after a previous signed feedback reply was rejected."""
from hashlib import sha256
import json

import pytest

from tests.unit.test_authored_study_measurement import authored
from tests.unit.test_inverse_live import REQUESTS, pending, reopen
from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_primary_planning_backend import planning_clients
from tests.unit.test_semantic_feedback_live import FIXTURES


pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]
CLARIFICATION = ("한 회차 끝과 다음 회차 첫 검토는 같은 한 번의 결정으로 처리해. "
                 "명시적으로 계속할 때만 제작하고, 사진 오류나 회수 미확정이면 기다려. "
                 "이전 배치 신호보다 이번 시편 회수 후의 새 비움 확인을 우선해.")


def resolution():
    return {"kind": "revise", "boundary": "shared_review_once", "evidence": [0, 1], "reason": "One explicit decision governs the cycle boundary.",
            "phase_decisions": {"vision": {"priority": "utm_clear_next_stage", "protect": ["next_stage:error"],
                                          "phase": "utm_clear_next_stage:analysis", "waiting": "utm_clear_next_stage:vision",
                                          "on_missing": "error", "evidence": [1, 2],
                                          "reason": "The current clearance observation outranks residual placement; errors stop."}}}


@pytest.mark.parametrize("stored_question", [False, True, 2, 3], ids=("direct", "unquoted_after_restart", "complete_after_scoped_question", "repair_mixed_family"))
async def test_scoped_resolution_via_existing_live_dialogue_and_reopened_native_ide(monkeypatch, tmp_path, planning_clients, stored_question):
    seed = json.loads((FIXTURES / "r4_scoped_repair.json").read_bytes())
    fixture = json.loads((FIXTURES / "rejected_feedback_semantics.json").read_bytes())
    rejected = json.loads((FIXTURES / "prior_feedback_repair.json").read_bytes())
    assert sha256(rejected["text"].encode()).hexdigest() == rejected["sha256"]
    question_source = json.loads((FIXTURES / "feedback_resolution_question.json").read_bytes())
    natural_answer = question_source["answer"]
    question = json.loads(question_source["question_raw"])["question"]
    assert sha256(question_source["question_raw"].encode()).hexdigest() == question_source["question_sha256"]
    first_explanation = question_source["operator"] if stored_question else CLARIFICATION
    followup = "> " + fixture["request"] + "\n\n" + first_explanation
    answer = resolution()
    completion = stored_question in (2,3)
    mixed = stored_question == 3
    captured = json.loads((FIXTURES / "mixed_phase_family.json").read_bytes())
    assert sha256(captured["raw"].encode()).hexdigest() == captured["sha256"]
    repair = {"kind":"revise","phase_decisions":{"vision":{"priority":"utm_clear_next_stage",
              "phase":"utm_clear_next_stage:analysis","waiting":"utm_clear_next_stage:vision"}},
              "reason":"Use the pending outcome from the already selected clearance observation."}
    selected_question = json.loads((FIXTURES / "answered_boundary_question.json").read_bytes())
    assert sha256(selected_question["raw"].encode()).hexdigest() == selected_question["sha256"]
    complete_request = "추천 뒤 한 번만 결정해. 앞서 정한 사진 오류와 비움 확인 기준을 적용해. 다시 묻지 말고 안전한 검토안을 작성해."


    if mixed:
        complete_request = captured["request"]

    def respond(packet, count):
        op = packet["operation"]
        if op == "classify_chat_request":
            if packet["message"] == "현재 검토안을 확인해.":
                return {"intent":"confirm_pending","pending_id":packet["pending_id"],"reason":"Explicit review request"}
            result = {"intent": "infer_experiment_route" if count == 1 else "revise_route_draft",
                      "pending_id": packet["pending_id"], "reason": "Plan review only."}
            if packet["message"] == fixture["request"] or packet["message"].startswith("> "):
                result["edit_contract"] = "feedback_cycle.v1"
            return result
        if op == "infer_experiment_graph":
            return authored()
        if op == "revise_experiment_graph":
            assert packet["request"] == seed["request"]
            return seed["primary"]
        if op == "repair_experiment_graph_revision":
            assert count == 5
            return fixture["parent_repair"]
        if op == "replan_experiment_feedback":
            assert count == 7
            return fixture["rejected"]
        if op == "repair_experiment_feedback":
            assert count == 8
            return rejected["text"]
        if op == "repair_feedback_phase":
            assert packet["view"] == "phase_family_repair.v1"
            assert packet["prior"]["provider_text_sha256"] == captured["sha256"]
            assert packet["previous_decision"] == json.loads(captured["raw"])
            assert packet["invalid_choices"]["vision"]["allowed_waiting"] == ["utm_clear_next_stage:vision"]
            return repair
        assert op == "resolve_feedback_decisions"
        assert packet["format"] == "feedback_resolution.v1"
        if packet["request"] == complete_request:
            assert completion and packet["view"] == "decision_completion.v1"
            assert packet["task"] == "complete_review_decisions"
            assert packet["answered_decision"] == "boundary"
            assert packet["question"] == json.loads(selected_question["raw"])["question"]
            assert "review_boundary" in packet["hold_sources"]
            return captured["raw"] if mixed else answer
        if packet["request"] == natural_answer:
            assert stored_question and packet["view"] == "clarification_answer.v2"
            assert packet["question"] == question and packet["operator_evidence"]
            assert packet["retained_plan"]["observation"] == "bo_observation.v1"
            context = packet["retained_context"]
            assert context["parent"] == {"revision":parent["revision"],"digest":parent["digest"],
                                         "effective_digest":parent["inverse_design"]["response_digest"]}
            assert context["protocol"]["replicates"] == 3
            endpoint, = context["protocol"]["endpoints"]
            assert (endpoint["metric"],endpoint["unit"]) == ("specific_energy_absorption_j_per_g","J/g")
            assert endpoint["parameters"]["mass_source"] == "slicer"
            assert endpoint["parameters"]["compression_window_mm"] == [0,15]
            assert endpoint["binding"] == "registered_study_measurement" and endpoint["evidence_status"] == "planned"
            assert context["study_reference"]["sha256"] == endpoint["study_sha256"]
            assert context["study_reference"]["parameter_bounds_mm"] == parent["study_reference"]["history"]["parameter_bounds_mm"]
            assert any(row["text"] == first_explanation for row in context["operator_answers"])
            assert all(sha256(row["text"].encode()).hexdigest() == row["sha256"] for row in context["operator_answers"])
            assert "boundary" in packet["decision_scope"] and "metric" not in packet["decision_scope"]
            assert "previous_rejection" not in packet and "source_tables" not in packet
            return selected_question["raw"] if completion else answer
        assert packet["request"] == first_explanation
        assert packet["retained"]["request"] == fixture["request"]
        return question_source["question_raw"] if stored_question else answer

    async with recorded_operator(monkeypatch, tmp_path, planning_clients, "vllm", scripted_reply=respond) as live:
        first = pending((await live.post(REQUESTS["gyroid"])).json())
        incumbent = pending((await live.post(seed["request"], expected=first["pending_id"])).json())
        parent = incumbent["request"]["draft"]
        assert parent["inverse_design"]["response_digest"] == fixture["parent_effective_digest"]
        failed = (await live.post(fixture["request"], expected=incumbent["pending_id"])).json()
        assert not failed["ok"] and live.controller._planning_pending_request() == incumbent
        restored = reopen(monkeypatch, live.controller, live.session)
        for session, expected in (("foreign-session", incumbent["pending_id"]), (live.session, first["pending_id"])):
            count = len(live.packets)
            invalid = await live.post(followup, expected=expected, session_id=session)
            assert invalid.status_code in {403, 409} or not invalid.json()["ok"]
            assert not any(p["operation"] != "classify_chat_request" for p in live.packets[count:])
            assert restored._planning_pending_request() == incumbent

        count = len(live.packets)
        changed_quote = "> " + fixture["request"] + "!" + "\n\n" + first_explanation
        changed = await live.post(changed_quote, expected=incumbent["pending_id"])
        assert not changed.json()["ok"]
        assert [p["operation"] for p in live.packets[count:]] == ["classify_chat_request"]
        assert restored._planning_pending_request() == incumbent

        count = len(live.packets)
        response = await live.post(followup, expected=incumbent["pending_id"])
        response.raise_for_status()
        assert response.json()["ok"], response.json().get("message")
        assert [p["operation"] for p in live.packets[count:]] == ["classify_chat_request", "resolve_feedback_decisions"]
        if stored_question:
            clarified = pending(response.json())
            assert response.json()["status"] == "route_edit_clarification"
            assert response.json()["message"] == question
            context = clarified["request"]["edit_question"]
            assert context["question"] == question and context["requested_change"] == followup
            assert context["parent_digest"] == parent["digest"]
            assert set(question_source["old_question_keys"]) <= context.keys()
            assert context["resolution_receipt"]["marker"]
            assert clarified["request"]["draft"] == parent
            restored = reopen(monkeypatch, restored, live.session)
            assert restored._planning_pending_request() == clarified
            before_answer = len(live.packets)
            assert not natural_answer.startswith("> ") and question not in natural_answer
            response = await live.post(natural_answer, expected=clarified["pending_id"])
            response.raise_for_status()
            assert response.json()["ok"], response.json().get("message")
            assert [p["operation"] for p in live.packets[before_answer:]] == ["classify_chat_request", "resolve_feedback_decisions"]
        if completion:
            scoped = pending(response.json())
            assert response.json()["status"] == "route_edit_clarification"
            assert scoped["request"]["draft"] == parent
            restored = reopen(monkeypatch,restored,live.session)
            count = len(live.packets)
            response = await live.post(complete_request, expected=scoped["pending_id"])
            assert [v["operation"] for v in live.packets[count:]] == ["classify_chat_request", "resolve_feedback_decisions"]
            if mixed:
                assert not response.json()["ok"] and restored._planning_pending_request() == scoped
                restored = reopen(monkeypatch,restored,live.session)
                count = len(live.packets)
                response = await live.post(complete_request, expected=scoped["pending_id"])
                assert [v["operation"] for v in live.packets[count:]] == ["classify_chat_request", "repair_feedback_phase"], response.json().get("message")
            assert response.json().get("status") == "route_design_proposed", response.json().get("message")
        updated = pending(response.json())
        draft = updated["request"]["draft"]
        assert draft["parent_digest"] == parent["digest"] and "reviewed_digest" not in updated["request"]
        native = (await live.editor(draft["digest"])).json()
        assert native["compilation_status"] == "compiled" and native["authored_graph"]["execution_enabled"] is False
        # R4 never published readiness for the two explicitly named numerical operations.
        review = draft["inverse_design"]["structured_review"]
        assert (review["status"], review["findings"]) == ("revised", [])
        assert not native["scientific_review"].get("branch_findings")
        assert native["scientific_review"]["status"] == "held"
        pending_software = {s["operation"]:s for s in draft["stages"] if s.get("availability_hold")}
        assert set(pending_software) == {"lhs_initial_design","botorch_candidate_selection"}
        assert pending_software["lhs_initial_design"]["required_inputs"] == ["parameter_space"]
        assert "bo_observation.v1" in pending_software["botorch_candidate_selection"]["required_inputs"]
        assert all(s["reported_status"] == "unknown" and s["report_source"] is None for s in pending_software.values())
        assert {s["availability_hold"] for s in pending_software.values()} <= set(native["scientific_review"]["findings"])
        method = draft["protocol"]["endpoints"][0]["method"]
        assert method and method == draft["inverse_design"]["proposed_protocol"]["endpoints"][0]["method"]
        scoped_owners = next(p for p in live.packets if p["operation"] == "resolve_feedback_decisions")["owners"]
        assert {"lhs_initial_design","botorch_candidate_selection"} <= set(scoped_owners["bo"]["operations"])
        assert scoped_owners["bo"]["ready_operations"] == []
        trace = native["operator_revision"]["feedback_replan"]
        assert trace["format"] == "feedback_resolution.v1" and trace["cycle"]["observation"] == "bo_observation.v1"
        assert trace["resolution"]["prior_provider_text_sha256"] == rejected["sha256"]
        assert trace["resolution"]["initial_provider_text_sha256"] == fixture["rejected_sha256"]
        if stored_question:
            from orchestrator.approval_binding import fingerprint
            assert trace["resolution"]["question_provider_text_sha256"] == (selected_question["sha256"] if completion else question_source["question_sha256"])
            assert trace["resolution"]["wire_digest"] == fingerprint(live.packets[-1])
            assert native["operator_revision"]["request"] == (complete_request if completion else natural_answer)
        if mixed:
            assert trace["resolution"]["phase_repair"]["provider_text_sha256"] == captured["sha256"]
        assert json.loads(draft["inverse_design"]["operator_edit"]["provider_text"]) == (repair if mixed else answer)
        assert '"provider_text":' not in json.dumps(native["operator_revision"])
        assert (await live.editor(parent["digest"])).status_code == 409
        reopened = reopen(monkeypatch, restored, live.session)
        assert (await live.editor(draft["digest"])).json() == native
        if mixed:
            denied = await live.post("현재 검토안을 확인해.", expected=updated["pending_id"])
            assert not denied.json()["ok"] and "protocol holds" in denied.json()["message"]
            assert reopened._planning_pending_request() == updated
        assert not reopened._state.run_metadata.get("runtime_approvals")
