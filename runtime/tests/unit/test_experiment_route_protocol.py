from copy import deepcopy
import time

import pytest

from app.bootstrap import load_runtime
from app.route_authoring import build_draft, inventory, verify_draft
from orchestrator.approval_binding import fingerprint


pytestmark = pytest.mark.usefixtures("handoff_no_external")


def proposal(graph, stages, protocol):
    return {"kind": "plan", "language": "en", "summary": protocol["question"], "graph_id": graph,
            "steps": [{"stage": stage, "purpose": purpose} for stage, purpose in stages],
            "protocol": protocol}


def packaging_request():
    return proposal("utm_test_flow", [
        ("idle", "Identify the packaging lot and planned conditions."),
        ("equipment", "Collect one force curve per coupon."),
        ("analysis", "Extract the protocol-defined peak for each coupon."),
        ("knowledge", "Retain all coupon results and condition labels."),
        ("complete", "Review per-condition peak forces.")], {
        "question": "Does corrugation direction affect the peak compression force of a packaging coupon?",
        "factors": ["Corrugation parallel or transverse to the loading axis"],
        "comparison": "Compare orientations from the same sheet at matched dimensions and loading rate.",
        "endpoints": [{"metric": "peak_force_n", "unit": "N", "stage": "analysis", "operation": None}],
        "sampling": "Randomly allocate distinct coupons; record the force curve through half the gauge length.",
        "replicates": 3, "limitations": ["One sheet does not characterize between-lot variability."]})


def slicer_request():
    request = proposal("printer_pipeline", [
        ("idle", "Fix the shared CAD input and slicer profile."),
        ("specimen", "Compare the two read-only job duration estimates."),
        ("complete", "Report both software estimates with the profile revision.")], {
        "question": "Which fixture layout has a lower slicer-estimated print duration?",
        "factors": ["Layout A or B"], "comparison": "Use the same part and slicer settings for both layouts.",
        "endpoints": [{"metric": "estimated_print_time_min", "unit": "min", "stage": "specimen",
                       "operation": "slice-estimate"}],
        "sampling": "One deterministic slicer prediction for each layout and pinned profile.",
        "replicates": 1, "limitations": ["The estimate does not measure machine elapsed time."]})
    request["steps"][1]["operation"] = "slice-estimate"
    return request


def add_slicer_report(controller):
    state = controller._state
    now = time.time()
    _, context, _ = inventory(controller)
    graph = next(g for g in context["graphs"] if g["id"] == "printer_pipeline")
    owner = graph["stages"]["specimen"]["owner"]
    report = {"owner": owner, "capability": "slice-estimate", "run_id": state.run_id,
              "cycle": state.loop_count, "specimen_id": (state.current_experiment_spec or {}).get("specimen_id"),
              "observed_at": now-4, "expires_at": now+300, "mode": state.mode.value, "source": "synthetic",
              "status": "ready", "evidence_refs": ["fixture:slicer-profile"], "quantity": "estimated_print_time_min",
              "units": ["min"]}
    state.run_metadata["availability_reports"] = {owner: {"slice-estimate": report}}
    return report


def draft(controller, request, *, objective=None):
    configs, env, owners = inventory(controller)
    if objective:
        env["objective"] = objective
    return build_draft(controller, request, configs, env, owners, None, "initial_request", "recorded")


def test_packaging_orientation_binds_analysis_protocol_and_constraints():
    controller = load_runtime()
    data = packaging_request()
    from agents.analysis.research_protocols import PROTOCOLS
    registered = PROTOCOLS["peak_force_n"]
    params = registered.parameters(None)
    obj = {"objective_hash": "fixture-objective", "required_stages": [], "holds": [],
           "metrics": [{"metric": registered.metric, "unit": registered.unit, "protocol": params}]}
    result = draft(controller, data, objective=obj)
    assert not result["protocol_holds"]
    endpoint, = result["protocol"]["endpoints"]
    assert (endpoint["method"], endpoint["binding"]) == (registered.method, "registered_protocol")
    assert endpoint["parameters"] == params and endpoint["requires"] == ["compression_curve"]
    assert result["protocol"]["replicates"] == 3
    obj["metrics"].append({"metric": "specific_energy_absorption_j_per_g", "unit": "J/g", "protocol": None})
    assert any("omits" in h and "specific_energy" in h for h in draft(controller, data, objective=obj)["protocol_holds"])


def test_software_duration_estimate_binds_to_reported_quantity_and_unit():
    controller = load_runtime()
    data = slicer_request()
    report = add_slicer_report(controller)
    result = draft(controller, data)
    endpoint, = result["protocol"]["endpoints"]
    assert result["protocol_holds"] == []
    assert endpoint["binding"] == "reported_operation" and endpoint["source"] == "synthetic"
    initial_receipt = endpoint["receipt"]
    report["units"] = ["s"]
    assert draft(controller, data)["protocol_holds"]
    data["protocol"]["endpoints"][0]["unit"] = "s"
    seconds = draft(controller, data)
    assert not seconds["protocol_holds"]
    assert seconds["protocol"]["endpoints"][0]["receipt"] != initial_receipt
    data["protocol"]["endpoints"][0]["metric"] = "machine_elapsed_time_s"
    assert draft(controller, data)["protocol"]["endpoints"][0]["binding"] == "unverified"
    report["run_id"] = "unrelated-run"
    with pytest.raises(ValueError, match="absent"):
        draft(controller, data)


def test_missing_replicates_wrong_units_and_unsupported_endpoints_hold_review():
    c = load_runtime()
    data = packaging_request()
    protocol = data["protocol"]
    protocol["endpoints"][0]["unit"] = "kN"
    protocol["replicates"] = None
    checked = draft(c, data)
    assert len(checked["protocol_holds"]) == 2
    protocol["endpoints"][0].update(metric="conductivity", unit="S/m", stage=None)
    assert draft(c, data)["protocol"]["endpoints"][0]["binding"] == "unverified"
    protocol["endpoints"].append(deepcopy(protocol["endpoints"][0]))
    with pytest.raises(ValueError, match="Duplicate"):
        draft(c, data)
    protocol["endpoints"].pop()
    data.pop("protocol")
    with pytest.raises(ValueError, match="requires an experimental protocol"):
        draft(c, data)


def test_old_sealed_route_remains_readable_without_generated_protocol():
    existing = {"kind": "plan", "graph_id": "utm_test_flow", "revision": 2, "stages": []}
    existing["digest"] = fingerprint(existing)
    verify_draft(existing)
    assert "protocol" not in existing
    existing["protocol"] = packaging_request()["protocol"]
    with pytest.raises(ValueError, match="changed"):
        verify_draft(existing)


def test_activated_objective_without_protocol_cannot_disappear_from_alternative():
    from objectives.schemas import ObjectiveSpec
    c = load_runtime()
    service = c._deps.agent_context.tools.resource("objective.service")
    spec = ObjectiveSpec(objective_id="packaging-force", version=1, name="Packaging force",
                         intent="Compare compression coupons", expression={"op": "metric", "metric_id": "peak_force_n"})
    service.create_draft(spec)
    assert service.validate(spec.objective_id, 1).valid
    preview = service.preview(spec.objective_id, 1, [{"observation_id": "fixture-1",
                              "metrics": {"peak_force_n": 20.0}, "fidelity": "synthetic", "quality_ok": True}])
    assert preview.usable_rows == 1
    decision = service.approve(spec.objective_id, 1, operator="fixture")
    service.activate(spec.objective_id, 1, run_id=c._state.run_id, operator="fixture")
    add_slicer_report(c)
    result = draft(c, slicer_request())
    assert result["objective_hash"] == decision.objective_hash
    assert result["objective_holds"] and any("peak_force_n" in reason for reason in result["protocol_holds"])


def test_provider_sampling_text_and_count_preserve_typed_contract():
    from app.route_authoring import Proposal
    request = packaging_request()
    protocol = request["protocol"]
    protocol["sampling"] = ("Prepare or select new rectangular polymer coupons of the same material and dimensions except thickness. "
                            "Use independent coupons for each replicate, with three coupons assigned to 2 mm thickness and three "
                            "coupons assigned to 3 mm thickness. Test all coupons using the same synthetic compression operation "
                            "and consistent setup/order handling.")
    protocol["replicates"] = "3 per condition"
    result = Proposal.model_validate(request).model_dump()["protocol"]
    assert result["sampling"] == protocol["sampling"]
    assert type(result["replicates"]) is int and result["replicates"] == 3
    protocol.update(sampling="s" * 640, replicates="10000")
    assert Proposal.model_validate(request).protocol.replicates == 10000
    protocol["sampling"] += "s"
    with pytest.raises(ValueError, match="sampling"):
        Proposal.model_validate(request)


@pytest.mark.parametrize("invalid", ["3 total", "2-4 per condition", "3 per group of 2", True,
                                     2.5, "３ per condition", "0", "10001", 10001])
def test_unclear_or_out_of_range_model_counts_are_rejected(invalid):
    from app.route_authoring import Proposal
    request = packaging_request()
    request["protocol"]["replicates"] = invalid
    with pytest.raises(ValueError, match="replicates"):
        Proposal.model_validate(request)
