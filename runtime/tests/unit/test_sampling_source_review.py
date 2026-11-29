"""Test design-time evidence availability independently of language and stage names."""
from copy import deepcopy

from app.plan_obligations import plan_obligations, sampling_evidence
from tests.unit.test_plan_obligations import plan


def tagged_controller():
    inputs, proposal = plan()
    inputs["capabilities"]["select"]["phase_contracts"] = {
        "baseline": {"operation":"initial_scan", "purpose":"sample_unobserved_parameter_point",
                     "requires":["frequency_range"], "produces":["reference_frequency"]},
        "tune": {"operation":"estimate", "purpose":"choose_candidate_from_eligible_observation",
                 "requires":["measured.damping"], "produces":["frequency"]}}
    proposal["steps"] = [{"stage":key} for key in ("idle", "select", "prepare", "assay", "review", "end")]
    proposal["protocol"]["sampling"] = "Die Ergebnisse der Vorgängerstudie werden als Trainingsdaten verwendet."
    proposal["design_basis"]["initial_observations"] = "none"
    inputs["studies"]["past"]["historical_campaign"] = {"status":"verified","scope":"historical_observations_only",
                                                        "completed_observations":42}
    return inputs, proposal


def codes(inputs, plan):
    return {finding["code"] for finding in plan_obligations(inputs, plan)}


def test_unresolved_initial_numeric_decision_holds_across_languages_and_port_names():
    inputs, doc = tagged_controller()
    original = deepcopy(doc)
    assert "initial_sampling_unresolved" in codes(inputs, doc)
    basis = sampling_evidence(inputs, doc)
    assert basis == {"initial_observations":"none", "supplied_observation_rows":0,
                     "historical_summary":{"source_id":"past", "completed_observations":42}}
    assert doc == original
    doc["protocol"]["sampling"] = "Entirely different prose."
    assert "initial_sampling_unresolved" in codes(inputs, doc)
    del inputs["studies"]["past"]["historical_campaign"]
    assert sampling_evidence(inputs, doc) == {"initial_observations":"none","supplied_observation_rows":0}


def test_declared_cold_start_or_an_earlier_measurement_needs_no_existing_rows():
    inputs, doc = tagged_controller()
    doc["design_basis"]["initial_observations"] = "new"
    assert "initial_sampling_unresolved" not in codes(inputs, doc)
    doc["design_basis"]["initial_observations"] = "none"
    doc["steps"][1]["operation"] = "initial_scan"
    assert "initial_sampling_unresolved" not in codes(inputs, doc)
    doc["steps"] = [{"stage":s} for s in ("idle", "prepare", "assay", "select", "review", "end")]
    assert "initial_sampling_unresolved" not in codes(inputs, doc)


def test_no_seed_claim_for_unrelated_owner_or_fixed_protocol():
    inputs, doc = tagged_controller()
    doc["design_basis"]["sampling_mode"] = "fixed"
    assert sampling_evidence(inputs, doc) is None
    assert "initial_sampling_unresolved" not in codes(inputs, doc)
    doc["design_basis"]["sampling_mode"] = "adaptive"
    inputs["capabilities"]["select"].pop("phase_contracts")
    assert "initial_sampling_unresolved" not in codes(inputs, doc)


def test_new_promises_sampling_but_cannot_feed_an_explicit_immediate_fit():
    inputs, doc = tagged_controller()
    doc["design_basis"]["initial_observations"] = "new"
    doc["steps"][1]["operation"] = "estimate"
    assert "initial_sampling_unresolved" in codes(inputs, doc)
    doc["steps"][1].pop("operation")
    del inputs["capabilities"]["select"]["phase_contracts"]["baseline"]
    assert "initial_sampling_unresolved" in codes(inputs, doc)
