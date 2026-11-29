"""Review model-authored experiment commitments without access to a reference topology."""
from copy import deepcopy

from app.plan_obligations import evidence_bindings, plan_obligations


def capability(reads=(), writes=(), predicates=(), operations=()):
    return {"evidence_inputs": list(reads), "evidence_outputs": list(writes),
            "predicates": list(predicates), "operations": list(operations)}


def plan(adaptive=True):
    caps = {
        "assay": capability(["specimen"], ["measured.damping"]),
        "select": capability(["measured.damping"], ["frequency"]),
        "prepare": capability(["frequency"], ["specimen"]),
        "review": capability(predicates=["safety_decision:continue", "safety_decision:stop", "safety_decision:error"]),
    }
    inputs = {"capabilities": caps, "roles": {"entry": "idle", "guard": "review", "success": "end", "failure": "fail"},
              "studies": {"past": {"metric": "loss_factor", "unit": "1", "method": "phase_lag.v2"}}}
    edges = [("idle", "prepare", None), ("prepare", "assay", None), ("assay", "review", None),
             ("review", "end", "safety_decision:stop"), ("review", "fail", "safety_decision:error")]
    links = []
    if adaptive:
        edges += [("review", "select", "safety_decision:continue"), ("select", "prepare", None)]
        links = [{"producer": "assay", "artifact": "measured.damping", "consumer": "select", "use": "same_trial"},
                 {"producer": "select", "artifact": "frequency", "consumer": "prepare", "use": "next_trial"}]
    doc = {"kind": "plan", "study_id": "past",
           "protocol": {"endpoints": [{"stage": "assay", "metric": "loss_factor", "unit": "1", "method": "phase_lag.v2"}]},
           "graph_edit": {"actions": [{"op": "connect", "source": s, "target": t, "when": when} for s,t,when in edges]},
           "design_basis": {"sampling_mode": "adaptive" if adaptive else "fixed",
                            "initial_observations": "new", "handoffs": links}}
    return inputs, doc


def codes(inputs, doc):
    return {entry["code"] for entry in plan_obligations(inputs, doc)}


def test_alternate_control_paths_do_not_require_direct_adjacency_or_campaign_specific_names():
    inputs, doc = plan()
    assert plan_obligations(inputs, doc) == []


def test_fixed_single_measurement_needs_no_feedback_loop_and_clarification_has_no_route():
    inputs, doc = plan(False)
    assert plan_obligations(inputs, doc) == []
    assert plan_obligations(inputs, {"kind": "clarify"}) == []


def test_study_precedes_generic_registry_and_missing_basis_does_not_mask_scientific_error():
    inputs, doc = plan()
    doc["protocol"]["endpoints"][0]["method"] = "generic_method"
    inputs["metric_protocols"] = {"loss_factor": {"method": "generic_method", "unit": "1"}}
    del doc["design_basis"]
    assert {"study_endpoint_mismatch", "design_basis_missing"} <= codes(inputs, doc)


def test_similar_artifact_names_and_undeclared_cross_stage_handoffs_cannot_create_feedback():
    inputs, doc = plan()
    inputs["capabilities"]["select"]["evidence_inputs"] = ["measured.damping.v2"]
    assert {"handoff_port_mismatch", "adaptive_feedback_unproven"} <= codes(inputs, doc)
    inputs["capabilities"]["select"]["evidence_inputs"] = ["measured.damping"]
    doc["design_basis"]["handoffs"][1]["consumer"] = "unselected"
    assert {"handoff_port_mismatch", "adaptive_feedback_unproven"} <= codes(inputs, doc)


def test_cycle_unrelated_to_observation_or_via_terminal_cannot_prove_adaptation():
    inputs, doc = plan()
    doc["design_basis"]["handoffs"].pop(0)
    assert "adaptive_feedback_unproven" in codes(inputs, doc)
    inputs, doc = plan()
    doc["graph_edit"]["actions"][2]["target"] = "end"
    doc["graph_edit"]["actions"].append({"op":"connect", "source":"end", "target":"select"})
    assert {"handoff_unreachable", "adaptive_feedback_unproven"} <= codes(inputs, doc)


def test_terminal_outcomes_and_summary_only_priors_are_checked_without_new_authority():
    inputs, doc = plan()
    doc["graph_edit"]["actions"][3]["target"] = "prepare"
    doc["design_basis"]["initial_observations"] = "available_rows"
    inputs["studies"]["past"]["historical_campaign"] = {"completed_observations": 15}
    original = deepcopy(doc)
    assert {"guard_terminal_outcome", "initial_rows_unavailable"} <= codes(inputs, doc)
    assert doc == original


def test_only_verified_versioned_state_projections_are_available():
    caps = {"a":capability(writes=["bo_observation.v1", "new_payload.v1"]),
            "b":capability(["bo_observation", "new_payload"])}
    assert evidence_bindings(caps) == {"bo_observation.v1": ["bo_observation"]}


def test_fixed_does_not_claim_next_trial_handoffs():
    inputs, doc = plan()
    doc["design_basis"]["sampling_mode"] = "fixed"
    assert "fixed_plan_next_trial" in codes(inputs, doc)


def bo_plan():
    inputs, doc = plan()
    inputs["capabilities"]["assay"]["evidence_outputs"] = ["bo_observation.v1"]
    inputs["capabilities"]["select"] = capability(
        ["bo_observation"], ["next_design_request.v1"], operations=["analysis_observation_admission", "design_request_handoff"])
    inputs["capabilities"]["select"]["phase_contracts"] = {
        "conditioned": {"purpose":"choose_candidate_from_eligible_observation", "operation":"botorch_candidate_selection",
                        "requires":["bo_observation.v1", "parameter_space"], "produces":["next_design_request.v1"]}}
    inputs["capabilities"]["prepare"]["evidence_inputs"] = ["next_design_request"]
    doc["design_basis"]["handoffs"][0]["artifact"] = "bo_observation.v1"
    doc["design_basis"]["handoffs"][1]["artifact"] = "next_design_request.v1"
    return inputs, doc


def test_adaptive_policy_needs_both_numeric_admission_and_a_used_candidate():
    inputs, doc = bo_plan()
    assert not codes(inputs, doc)
    doc["design_basis"]["handoffs"].pop(0)
    assert {"admitted_observation_unproven", "adaptive_feedback_unproven"} <= codes(inputs, doc)
    inputs, doc = bo_plan()
    doc["design_basis"]["handoffs"].pop()
    assert {"candidate_consumption_unproven", "adaptive_feedback_unproven"} <= codes(inputs, doc)


def test_auxiliary_report_in_another_cycle_cannot_satisfy_the_policy_feedback_witness():
    inputs, doc = bo_plan()
    doc["design_basis"]["handoffs"][1]["use"] = "same_trial"
    inputs["capabilities"]["assay"]["evidence_outputs"].append("audit_summary")
    inputs["capabilities"]["review"]["evidence_inputs"] = ["audit_summary"]
    doc["design_basis"]["handoffs"].append({"producer":"assay", "artifact":"audit_summary",
                                           "consumer":"review", "use":"next_trial"})
    assert "acquisition_cycle_unproven" in codes(inputs, doc)


def test_a_phase_can_declare_a_port_without_turning_another_phase_into_a_required_stage():
    inputs, doc = plan()
    cap = inputs["capabilities"]["select"]
    cap["evidence_inputs"] = cap["evidence_outputs"] = []
    cap["phase_contracts"] = {
        "feedback": {"purpose":"choose_candidate_from_eligible_observation", "operation":"tune",
                     "requires":["measured.damping", "experiment_bounds"], "produces":["frequency"]},
        "calibrate": {"purpose":"calibrate", "operation":"check_offset", "requires":["reference"], "produces":["offset"]},
    }
    assert plan_obligations(inputs, doc) == []
    doc["design_basis"]["handoffs"][0]["artifact"] = "measured.damping.v2"
    assert "admitted_observation_unproven" in codes(inputs, doc)


def test_an_owner_used_for_initial_calibration_need_not_run_its_optional_adaptive_mode():
    inputs, doc = plan()
    inputs["capabilities"]["cal"] = capability()
    inputs["capabilities"]["cal"]["phase_contracts"] = {
        "alternative": {"purpose":"choose_candidate_from_eligible_observation", "operation":"infer",
                        "requires":["background"], "produces":["new_calibration"]}}
    doc["graph_edit"]["actions"][0]["target"] = "cal"
    doc["graph_edit"]["actions"].append({"op":"connect", "source":"cal", "target":"prepare"})
    assert not codes(inputs, doc)
