"""Exercise the provider vocabulary against an immutable, genuine pre-fix completion."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from agents.core.orchestrator.experiment_route import InferredRoute, inverse_route_response_schema, route_inference_packet
from app.planning_brief import equipment_bindings
from graphs.agent_route_preview import compile_agent_route


def inputs():
    return {
        "roles": {"entry": "idle", "guard": "guardian", "success": "complete", "failure": "error"},
        "capabilities": {
            "design": {"operations": ["design_candidate"], "availability": {}},
            "equipment": {"operations": ["read_output"], "availability": {"read_output": {"status": "ready"}}},
            "guardian": {"operations": [], "availability": {}},
        },
        "equipment": {"devices": [
            {"connection": "unknown", "stage": None, "ref": None, "capabilities": []},
            {"connection": "simulated", "stage": "equipment", "ref": "synthetic", "capabilities": ["read_output"]}
        ]},
        "studies": {"ref-coupon": {}},
        "knowledge_evidence": {"sources": [{"source_id": "ref-coupon", "revision": "pinned"}]},
    }


def test_genuine_gemma_stage_aliases_and_unconnected_handle_are_outside_wire_contract():
    source = Path(__file__).parent / "fixtures/gemma31b_unbound_route.json"
    raw = source.read_bytes()
    assert sha256(raw).hexdigest() == "97c36ed1e9d1b3faca1ac87e950befae5e8880486120f1a96dd2135378b0e454"
    candidate = InferredRoute.model_validate_json(raw)
    data = inputs()
    schema = inverse_route_response_schema(data).schema
    defs = schema["$defs"]
    assert candidate.steps[0].stage == "initial_design"
    assert candidate.steps[0].stage not in defs["Step"]["properties"]["stage"]["enum"]
    assert {candidate.graph_edit.actions[0].stage, "guardian"}.isdisjoint(defs["AddNode"]["properties"]["stage"]["enum"])
    assert {"entry", "success"}.isdisjoint(defs["Connect"]["properties"]["target"]["enum"])
    assert candidate.equipment_bindings[0].ref == "windows_pyautogui"
    assert schema["properties"]["equipment_bindings"] == {"const": []}
    with pytest.raises(ValueError, match="Unknown capability"):
        compile_agent_route(candidate, data)
    with pytest.raises(ValueError, match="connection evidence"):
        equipment_bindings(candidate, data["equipment"])


def test_real_role_values_and_ready_operations_bound_per_request():
    data = inputs()
    data["equipment"]["devices"].append({"connection": "connected", "stage": "equipment", "ref": "sample-scale-A",
                                         "capabilities": ["read_output"]})
    shape = inverse_route_response_schema(data)
    packet = route_inference_packet("plan a measurement", data, response_format=shape)
    assert packet["response_schema"] is shape.schema
    assert packet["response_schema"] == inverse_route_response_schema(data).schema
    defs = shape.schema["$defs"]
    assert defs["AddNode"]["properties"]["stage"]["enum"] == ["design", "equipment"]
    assert defs["Step"]["properties"]["operation"]["anyOf"][0]["enum"] == ["read_output"]
    assert "idle" not in defs["Connect"]["properties"]["target"]["enum"]
    assert "complete" not in defs["Connect"]["properties"]["source"]["enum"]
    binding = shape.schema["properties"]["equipment_bindings"]["items"]["properties"]
    assert binding == {"stage": {"const": "equipment"}, "ref": {"const": "sample-scale-A"},
                       "operation": {"type": "string", "enum": ["read_output"]}}
    assert shape.schema["properties"]["evidence_ids"]["items"]["enum"] == ["ref-coupon"]
    assert "source_graph" not in json.dumps(packet)
    data["capabilities"]["equipment"]["availability"]["read_output"]["status"] = "busy"
    assert inverse_route_response_schema(data).schema["$defs"]["Step"]["properties"]["operation"] == {"type": "null"}
    assert "read_output" in json.dumps(shape.schema["$defs"]["Step"]["properties"]["operation"])


def test_empty_inventory_still_admits_clarification_without_physical_binding():
    data = {"roles": {}, "capabilities": {}, "studies": {}}
    schema = inverse_route_response_schema(data).schema
    assert schema["properties"]["steps"] == {"const": []}
    assert schema["properties"]["graph_edit"] == {"type": "null"}
    assert schema["properties"]["evidence_ids"] == {"const": []}
    assert schema["properties"]["equipment_bindings"] == {"const": []}
    clarification = InferredRoute(kind="clarify", language="en", summary="Which measure is required?", steps=[])
    assert not clarification.equipment_bindings
