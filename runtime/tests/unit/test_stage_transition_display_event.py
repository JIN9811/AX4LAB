from app.controller import MainController


def test_stage_transition_remains_trace_only_and_attention_survives_compaction():
    controller = MainController.__new__(MainController)
    event = controller._compact_event_for_buffer({
        "event_id": "transition-1", "run_id": "run-1",
        "event_type": "stage_transition", "type": "edge.traversed",
        "payload": {"from_stage": "design", "to_stage": "specimen", "large_unrelated": [1, 2, 3]},
    })
    assert event["payload"] == {"from_stage": "design", "to_stage": "specimen"}
    payload = {"run_id": "run-1", "agent_id": "specimen", "attention_id": "run-1:1:print",
               "checkpoint": "print_started", "view_action": "printer_video", "loop_index": 1,
               "presentation_only": True}
    event = controller._compact_event_for_buffer({"event_type": "agent.attention_requested", "payload": payload})
    assert event["payload"] == payload


def test_warning_identity_and_resolution_survive_only_as_display_metadata():
    controller = MainController.__new__(MainController)
    incident = controller._compact_event_for_buffer({
        "event_type": "incident.recorded", "run_id": "run-1",
        "payload": {"guardian_gate_id": "g1", "incident_record": {
            "incident_id": "g1", "status": "open", "source": "guardian_gate",
            "root_cause_hypotheses": ["raw"], "evidence_refs": ["private"],
        }}
    })
    assert incident["payload"] == {"guardian_gate_id": "g1", "incident_record": {
        "incident_id": "g1", "status": "open", "source": "guardian_gate"}}
    alert = controller._compact_event_for_buffer({
        "event_type": "hardware.alert", "payload": {"hardware_alert": {
            "alert_id": "a1", "device_id": "printer-1", "lifecycle": "active",
            "device_identity": {"private": "excluded"},
        }}
    })
    assert alert["payload"]["hardware_alert"] == {
        "alert_id": "a1", "device_id": "printer-1", "lifecycle": "active"}
    resolved = controller._compact_event_for_buffer({
        "event_type": "hardware_alert.resolved", "payload": {
            "alert_id": "a1", "resolution": {"observation": {"extra": "raw"}},
        }
    })
    assert resolved["payload"] == {"alert_id": "a1"}

def test_operator_attention_preserves_warning_scope_on_the_bounded_session_page():
    records = [{"run_id": "run-1", "source": "hardware_alert", "incident_id": f"device-{i}",
                "status": "open", "evidence_refs": ["raw"]} for i in range(8)]
    metadata = MainController._compact_planning_run_metadata({
        "incident_records": records,
        "hardware_alerts": [{"run_id": "run-1", "alert_id": "device-7", "lifecycle": "active",
                             "device_identity": {"private": "excluded"}}],
    })
    assert len(metadata["incident_records"]) == 6
    assert metadata["incident_records"][0] == {
        "run_id": "run-1", "source": "hardware_alert", "incident_id": "device-2", "status": "open"}
    assert metadata["hardware_alerts"] == [{"run_id": "run-1", "alert_id": "device-7", "lifecycle": "active"}]


def test_attention_retains_only_linked_prior_gate_evidence_and_current_workcell_reason():
    scope = dict(run_id="r", experiment_id="e", loop_id=0)
    gates = [
        dict(scope, gate_id="notice", phase="pre_run", decision="allow_with_warning",
             reason_code="GRAPH_REVIEW_UNVERIFIED", ok_for_next_stage=True,
             alarms=[dict(reason_code="GRAPH_REVIEW_UNVERIFIED", severity="warning", trace="raw")]),
        dict(scope, gate_id="failed", decision="block", audit_log={
            "lifecycle": "resolved", "resolved_by": "verified", "resolved_at": "t", "trace": "raw"}),
        dict(scope, gate_id="verified", decision="allow", ok_for_next_stage=True, audit_log={"trace": "raw"}),
        dict(scope, gate_id="unrelated", decision="allow", audit_log={"trace": "raw"}),
    ] + [dict(scope, gate_id=f"last-{i}", decision="allow") for i in range(20)]
    incidents = [dict(run_id="r", incident_id=k, status="open", source="guardian_gate") for k in ("notice", "failed")]
    metadata = MainController._compact_planning_run_metadata(dict(guardian_gates=gates, incident_records=incidents,
        workcell={"run_id": "r", "id": "ticket", "status": "held", "reason": "BUSY", "request": "raw"}))
    rows = metadata["guardian_attention_gates"]
    assert [r["gate_id"] for r in rows] == ["notice", "failed", "verified"]
    assert rows[0]["alarms"] == [{"reason_code": "GRAPH_REVIEW_UNVERIFIED", "severity": "warning"}]
    assert rows[1]["audit_log"] == {"lifecycle": "resolved", "resolved_by": "verified", "resolved_at": "t"}
    assert "raw" not in str(rows)
    assert metadata["workcell"] == {"run_id": "r", "id": "ticket", "status": "held", "reason": "BUSY"}
    assert len(metadata["guardian_gates"]) == 20
