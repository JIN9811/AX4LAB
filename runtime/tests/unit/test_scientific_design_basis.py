"""The authoring vocabulary describes evidence and protocols without selecting a route."""
import json

import pytest
from pydantic import ValidationError

from agents.core.orchestrator import experiment_route as routes
from backends.llm_backend import LLMResponse


def inputs():
    return {
        "roles": {"entry": "start", "success": "done"},
        "capabilities": {
            "meter": {"evidence_outputs": ["curve"]},
            "assess": {"evidence_inputs": ["curve"], "evidence_outputs": ["score"]},
        },
        "studies": {"paper-A": {"metric": "load", "unit": "N", "method": "peak.v1"}},
        "metric_protocols": {"load": {"unit": "N", "method": "offset.v1"}},
    }


def test_writer_can_choose_measurement_and_artifact_from_the_scoped_packet():
    packet = routes.route_inference_packet("measure response", inputs())
    schema = packet["response_schema"]
    assert "design_basis" in schema["required"]
    defs = schema["$defs"]
    witness = defs["EvidenceHandoff"]["properties"]
    assert witness["artifact"]["enum"] == ["curve", "score"]
    assert witness["producer"]["enum"] == ["assess", "meter"]
    assert witness["consumer"]["enum"] == ["assess"]
    assert defs["Endpoint"]["properties"]["method"]["anyOf"][0]["enum"] == ["offset.v1", "peak.v1"]
    assert "previous_agent_design" not in packet
    assert "review_feedback" not in packet
    assert "connections" not in packet["inputs"]
    assert packet["measurement_choices"] == [
        {"metric": "load", "unit": "N", "method": "offset.v1", "source": "metric_registry"},
        {"metric": "load", "unit": "N", "method": "peak.v1", "source": "study", "study_id": "paper-A"},
    ]
    changed = inputs()
    del changed["capabilities"]["assess"]
    del changed["studies"]["paper-A"]
    shrunk = routes.route_inference_packet("measure response", changed)
    assert len(shrunk["measurement_choices"]) == 1
    assert shrunk["response_schema"]["$defs"]["DesignBasis"]["properties"]["handoffs"] == {"const": []}


def test_original_response_survives_json_normalization_and_clarification_has_no_design():
    answer = {"kind": "clarify", "language": "ko", "summary": "측정 단위는 무엇인가요?", "steps": []}
    raw = json.dumps(answer, indent=2, ensure_ascii=False)
    response = LLMResponse(model="test", text=raw, raw={"ax4lab_delivery": {"provider": "vllm", "model": "test", "endpoint": "local"}})
    received = routes.ExperimentRouteProposal.from_reply("request", response)
    assert received.provider_text == raw
    with pytest.raises(ValidationError):
        routes.InferredRoute.model_validate({**answer, "design_basis": {
            "sampling_mode": "fixed", "initial_observations": "none", "handoffs": [],
        }})


def test_operation_specific_evidence_is_available_without_inventing_a_destination():
    scope = inputs()
    scope["capabilities"] = {
        "observe": {"phase_contracts": {"measure": {"requires": ["specimen"], "produces": ["raw_curve"]}}},
        "analyze": {"phase_contracts": {"fit": {"requires": ["raw_curve"], "produces": ["fit_quality"]}}},
    }
    schema = routes.inverse_route_response_schema(scope).schema
    props = schema["$defs"]["EvidenceHandoff"]["properties"]
    assert props["producer"] == {"type": "string", "enum": ["analyze", "observe"]}
    assert props["artifact"] == {"type": "string", "enum": ["fit_quality", "raw_curve"]}
    assert props["consumer"] == {"type": "string", "enum": ["analyze", "observe"]}
