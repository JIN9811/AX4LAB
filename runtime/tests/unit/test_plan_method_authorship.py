"""An authored scientific method can be validated without supplying one to the model."""
import pytest

from agents.core.orchestrator.experiment_route import ExperimentProtocol
from app.route_authoring import review_protocol
from tests.unit.test_authored_route_flow import fixture_program
from tests.unit.test_experiment_route_protocol import packaging_request, slicer_request
from tests.unit.test_inverse_live import REQUESTS, live_route, pending


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("selected_study", [False, True])
async def test_live_keeps_missing_sea_method_as_a_question(monkeypatch, tmp_path, selected_study):
    answer = fixture_program("gyroid")
    if not selected_study:
        answer.pop("study_id")
    # These are the precise endpoint fields in the historical Gemma first reply.
    endpoint = {"metric": "specific_energy_absorption_j_per_g", "unit": "J/g", "stage": "analysis"}
    answer["protocol"]["endpoints"] = [endpoint]
    async with live_route(monkeypatch, tmp_path, lambda _: answer) as live:
        record = pending(await live.post(REQUESTS["gyroid"]))["request"]
        draft = record["draft"]
        assert draft["inverse_design"]["proposed_protocol"]["endpoints"] == [endpoint]
        reviewed, = draft["protocol"]["endpoints"]
        assert reviewed["binding"] == "unverified" and "method" not in reviewed
        assert not {"requires", "parameters"} & reviewed.keys()
        assert any("측정법" in reason for reason in draft["protocol_holds"])
        assert "reviewed_digest" not in record


@pytest.mark.parametrize("reported", [False, True])
def test_authored_device_quantity_still_requires_its_operation_receipt(reported):
    request = slicer_request()
    owner = "specimen_agent"
    op = "slice-estimate"
    report = {"status": "ready", "quantity": "estimated_print_time_min", "units": ["min"],
              "source": "synthetic", "receipt": "test-slice-receipt"}
    context = {"objective": {}, "metric_protocols": {}, "owner_reports": {owner: {op: report} if reported else {}}}
    stages = [{"stage": "specimen", "owner": owner, "operation": op}]
    reviewed, holds = review_protocol(ExperimentProtocol.model_validate(request["protocol"]),
                                      stages, context, authored=True)
    endpoint, = reviewed["endpoints"]
    assert "method" not in endpoint
    if reported:
        assert not holds and endpoint["binding"] == "reported_operation" and endpoint["receipt"] == report["receipt"]
    else:
        assert holds and endpoint["binding"] == "unverified" and "receipt" not in endpoint


@pytest.mark.parametrize("authored", [True, False])
def test_unique_peak_force_method_shows_registry_origin_only_in_new_review(authored):
    protocol = ExperimentProtocol.model_validate(packaging_request()["protocol"])
    context = {"objective": {}, "metric_protocols": {"peak_force_n": {
        "method": "peak_force.v1", "unit": "N", "source_owners": ["equipment_agent"], "owner": "analysis_agent",
        "requires": ["compression_curve"], "requires_objective_parameters": False}}}
    stages = [{"stage": "equipment", "owner": "equipment_agent"}, {"stage": "analysis", "owner": "analysis_agent"}]
    review, holds = review_protocol(protocol, stages, context, authored=authored)
    endpoint, = review["endpoints"]
    assert not holds and endpoint["method"] == "peak_force.v1"
    assert endpoint.get("method_source") == ("metric_registry" if authored else None)
