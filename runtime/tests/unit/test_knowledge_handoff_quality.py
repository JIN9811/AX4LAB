"""A later observation may replace the last agent payload, but not its matching receipts."""
import pytest

from knowledge.pattern_miner import build_agent_performance_records


def _metadata():
    review = {"status": "accepted", "scope_valid": True, "run_id": "r", "loop_id": 0}
    stop = {"ok": True, "status": "STOPPED", "source": "saved_mtc", "session_id": "s", "robot_run_id": "bot"}
    common = {"completion_status": "verified_complete", "handoff_status": "ready_for_equipment",
              "robot_run_id": "bot", "rollout_stop": stop}
    return {
        "design_report": {"handoff_to_specimen": {"status": "ready"}},
        "design_candidate": {"schema": "design_candidate.v1", "run_id": "r", "loop_index": 1, "specimen_id": "a"},
        "vision_agent_payload": {"utm_clear_execution": {"state": "done"}},
        "vision_signal": {"schema": "vision_signal.v1", "run_id": "r", "loop_id": "loop-0", "specimen_id": "a"},
        "equipment_result": {"run_id": "r", "specimen_id": "a", "loop_id": 0},
        "robot_task_result": dict(common, schema="robot_task_result.v1", run_id="r", specimen_id="a",
                                  loop_id="loop-0", episode_id="s", status="warning", warnings=[]),
        "manipulation_result": dict(common, workflow="saved_mtc", status="SUCCEEDED", ok=True, session_id="s"),
        "utm_verifications": {"verification_1": {"confirmed": True, "status": "confirmed", "evidence": {
            "session_id": "s", "vision_decision": dict(review), "manipulation_result_decision": dict(review)}}},
        "guardian_agent_payload": {"guardian_gate": {"stage": "guardian", "phase": "post", "run_id": "r",
            "loop_id": 0, "gate_id": "g", "guardian_decision": {"schema": "guardian_decision.v1",
            "decision_id": "g", "stage": "guardian", "decision": "allow"}}},
    }


def _records(metadata):
    return {r.stage: r for r in build_agent_performance_records(
        run_id="r", metadata=metadata, current_stage="knowledge", analysis_payload={},
        retry_counters={}, knowledge_artifacts=[])}


def test_separate_evidence_is_present_and_confirmed_placement_is_no_longer_pending():
    m = _metadata()
    records = _records(m)
    for stage in ("design", "vision", "manipulation", "guardian"):
        assert records[stage].signals["missing_required_fields"] == []
        assert records[stage].status == "success"
    assert m["robot_task_result"]["status"] == "warning"  # immutable producer evidence


@pytest.mark.parametrize("field", ["run_id", "specimen_id", "loop_id", "schema"])
def test_stale_or_malformed_receipt_is_not_used(field):
    m = _metadata()
    m["vision_signal"][field] = "different"
    assert _records(m)["vision"].signals["missing_required_fields"] == ["vision_signal"]


def test_unrelated_gate_does_not_clear_a_missing_guardian_decision():
    m = _metadata()
    m["guardian_agent_payload"]["guardian_gate"]["stage"] = "equipment"
    assert _records(m)["guardian"].signals["missing_required_fields"] == ["guardian_decision"]


@pytest.mark.parametrize("fault", ["warning", "session", "pending", "failed", "rejected", "scope", "wrong_robot"])
def test_keep_real_or_unreviewed_robot_warning(fault):
    m = _metadata()
    packet = m["robot_task_result"]
    evidence = m["utm_verifications"]["verification_1"]["evidence"]
    if fault == "warning":
        packet["warnings"] = ["unexpected contact"]
    elif fault == "session":
        evidence["session_id"] = "other"
    elif fault == "pending":
        packet["completion_status"] = "reported_complete"
    elif fault == "failed":
        m["manipulation_result"]["status"] = "FAILED"
    elif fault == "rejected":
        evidence["vision_decision"]["status"] = "rejected"
    elif fault == "scope":
        evidence["manipulation_result_decision"]["scope_valid"] = False
    else:
        packet["robot_run_id"] = "unknown"
    assert _records(m)["manipulation"].signals["warnings"]


def test_planned_endpoint_summary_distinguishes_both_ranges_and_retains_current_alerts():
    from agents.core.knowledge.agent import measurement_summary
    metrics = {"peak_force_N": 970., "displacement_at_peak_mm": 3.2, "peak_force_limit_mm": 25.,
               "full_curve_peak_force_N": 1200., "peak_force_limit_reached": True,
               "curve_quality": {"ok": True, "peak_at_planned_end": True, "measured_end_travel_mm": 35.}}
    text = measurement_summary(metrics, [], "stale warning")
    assert "970" in text and "1200" in text and "25" in text and "35" in text and "3.2" in text
    assert "stale warning" not in text
    assert measurement_summary(metrics, ["sensor"], "sensor warning") == "sensor warning"
    metrics["curve_quality"]["peak_at_planned_end"] = False
    assert measurement_summary(metrics, [], "ordinary") == "ordinary"


def test_bo_checkpoint_is_superseding_and_single_use(tmp_path):
    from app.saved_runs import selection
    folder = tmp_path / "run/recovery"
    folder.mkdir(parents=True)
    for name in ("qm_knowledge.json", "qm_knowledge.claim", "qm_bo.json"):
        (folder / name).touch(mode=0o600)
    assert selection(tmp_path, "run") == folder / "qm_bo.json"
    (folder / "qm_bo.claim").touch(mode=0o600)
    with pytest.raises(ValueError):
        selection(tmp_path, "run")
