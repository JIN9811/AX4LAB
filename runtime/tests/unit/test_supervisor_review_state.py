"""Operator projections must reflect active work, preserving the original audit."""
import pytest

from orchestrator.state import OrchestratorState, Stage
from orchestrator.supervisor import build_orchestrator_control_plane_snapshot, build_orchestrator_followup
from policies.guardian_gate import guardian_gate


def state():
    return OrchestratorState(run_id="r", experiment_id="e", stage=Stage.KNOWLEDGE,
                             active_goal="goal", current_experiment_spec={
                                 "geometry_type": "gyroid", "material": "PLA",
                                 "test_protocol": "compression", "objective_type": "strength"})


def snapshot(s):
    return build_orchestrator_control_plane_snapshot(state=s)


def test_pass_and_resolved_incident_leave_no_warning():
    s = state()
    gate = guardian_gate(state=s, stage="knowledge", phase="post", payload={"ok": True})
    old = {"gate_id": "old", "decision": "block", "reason_code": "FAULT", "risk_score": .78,
           "audit_log": {"lifecycle": "resolved", "resolved_by": gate["gate_id"]}}
    incident = {"incident_id": "old", "reason_code": "FAULT", "status": "resolved", "risk_score": .78}
    s.run_metadata.update(guardian_gates=[old, gate], latest_guardian_gate=gate, incident_records=[incident])
    report = snapshot(s)
    assert report["risk_register"]["status"] == "clear"
    assert report["risk_register"]["risk_score"] == 0
    assert report["next_action"]["confidence"] == 1
    assert s.run_metadata["incident_records"] == [incident]
    old["audit_log"].pop("resolved_by")
    assert snapshot(s)["risk_register"]["status"] == "blocked"


def test_zero_coverage_is_reported():
    s = state()
    for coverage, expected in [({"retrieval_coverage": 0.0}, "ok"), ({}, "warning")]:
        view = build_orchestrator_followup(state=s, stage=s.stage, trigger="post_stage",
                                          payload={"knowledge": coverage})
        assert view["status"] == expected


def test_consumed_operator_note_is_not_an_alert_or_a_question():
    s = state()
    note = {"followup_id": "op", "status": "consumed", "message": "결과를 표로 보여주세요"}
    s.run_metadata["operator_followup_queue"] = [note]
    view = build_orchestrator_followup(state=s, stage=s.stage, trigger="operator_followup",
                                      payload={"operator_followup": note})
    assert view["operator_followup"]["message"] == note["message"]
    assert view["status"] == "ok" and not view["concerns"]
    assert snapshot(s)["followup_questions"]["status"] == "clear"


@pytest.mark.parametrize("status, count", [("pending", 1), ("approved", 0), ("rejected", 0)])
def test_only_matching_answered_approval_retires_duplicate_prompts(status, count):
    s = state()
    gate = guardian_gate(state=s, stage="knowledge", phase="post", payload={"requires_approval": True})
    question = build_orchestrator_followup(state=s, stage=s.stage, trigger="post_stage", guardian_context=gate)
    review = {"approval_id": "a", "source": "guardian_gate", "guardian_gate_id": gate["gate_id"], "status": status}
    s.run_metadata.update(orchestrator_followups=[question, question.copy()], runtime_approvals={"a": review})
    report = snapshot(s)
    assert report["followup_questions"]["requires_response_count"] == count
    assert report["approval_summary"]["blocked_count"] == int(status == "rejected")
    assert question["requires_response"] and gate["decision"] == "require_human_approval"
    review["guardian_gate_id"] = "unrelated"
    assert snapshot(s)["followup_questions"]["requires_response_count"] == 1


def test_resumed_handoff_uses_fresh_guardian_reading_without_reasking():
    from orchestrator.approval_binding import fingerprint
    from policies.guardian_condition import condition_id, guardian_review_hold

    s = state()
    original = guardian_gate(state=s, stage="knowledge", phase="post", payload={"requires_approval": True})
    original["created_at"] = "2026-01-02T00:00:00+00:00"
    reviewed = {"approval_id": "a", "source": "guardian_gate", "guardian_gate_id": original["gate_id"],
                "status": "approved", "stage": "knowledge", "guardian_gate": original,
                "condition_id": condition_id(original), "binding": {"run_id": "r", "stage": "knowledge"},
                "resolved_at": "2026-01-02T00:01:00+00:00"}
    s.run_metadata.update(runtime_approvals={"a": reviewed}, guardian_gates=[original])

    def report():
        return build_orchestrator_followup(state=s, stage=s.stage, trigger="post_stage",
                                          payload={"knowledge": {"retrieval_coverage": 0.0}},
                                          guardian_context=original)

    assert guardian_review_hold(s)
    assert report()["status"] == "warning"
    assert not report()["requires_response"]
    fresh = guardian_gate(state=s, stage="knowledge", phase="post", payload={"ok": True})
    fresh["created_at"] = "2026-01-02T00:02:00+00:00"
    fresh["audit_log"]["reviewed_route_digest"] = fingerprint(reviewed["binding"])
    s.run_metadata["guardian_gates"].append(fresh)
    assert not guardian_review_hold(s)
    assert report()["status"] == "ok"
    assert not report()["requires_response"]
    assert original["decision"] == "require_human_approval"
    fresh["audit_log"]["reviewed_route_digest"] = "changed"
    assert report()["status"] == "warning"
    assert guardian_review_hold(s)
