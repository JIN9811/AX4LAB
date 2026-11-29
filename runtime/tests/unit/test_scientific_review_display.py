from app.route_editor import scientific_review_display


def test_old_receipt_has_no_structured_review_panel():
    assert scientific_review_display({"inverse_design": {}}) == {}


def test_visible_contract_projects_only_final_proposal_and_recorded_attempts():
    issue = {"code": "bad_method", "detail": "Choose the cited study method.", "evidence": ["metric_protocols"]}
    basis = {"sampling_mode": "adaptive", "initial_observations": "new",
             "handoffs": [{"producer": "analyze", "consumer": "select", "artifact": "curve", "use": "next_trial"}]}
    draft = {"protocol": {"endpoints": [{"metric": "old"}]}, "inverse_design": {
        "input_digest": "revision", "design_basis": basis, "proposed_protocol": {"endpoints": [
            {"metric": "peak_force", "unit": "N", "method": "peak.v1", "stage": "analysis"}]},
        "structured_review": {"status": "revised", "initial": {"packet_digest": "first", "provider_text": "private fixture",
                               "findings": [issue]}, "findings": []}}}
    display = scientific_review_display(draft)["scientific_review"]
    assert display["response_count"] == 2
    assert display["status"] == "revised"
    assert display["initial_findings"] == [issue["detail"]] and display["findings"] == []
    assert display["endpoints"] == [{"metric": "peak_force", "unit": "N", "method": "peak.v1"}]
    assert display["design_basis"] == basis and "private fixture" not in str(display)
    draft["inverse_design"]["input_digest"] = "first"
    draft["inverse_design"]["structured_review"].update(status="held", findings=[issue])
    held = scientific_review_display(draft)["scientific_review"]
    assert held["response_count"] == 1 and held["findings"] == [issue["detail"]]
