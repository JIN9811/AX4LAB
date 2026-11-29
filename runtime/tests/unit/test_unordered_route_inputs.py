import json
from copy import deepcopy
from pathlib import Path

import yaml
import pytest

from agents.base_agent import primary_planning_backend
from agents.core.orchestrator.agent import OrchestratorAgent
from agents.core.orchestrator.experiment_route import inverse_route_response_schema, route_inference_packet
from app.inverse_authoring import blind_context
from tests.unit.test_inverse_authoring_contract import Catalog, fixture
from tests.unit.test_primary_planning_backend import planning_clients


def independent_packet(tmp_path):
    context = fixture(tmp_path)
    path = tmp_path / "graphs/modules/sample/module.yaml"
    module = yaml.safe_load(path.read_text())
    module["module"]["io_contract"]["planning"] = {
        "reads": ["coupon.report", "batch.specification"],
        "writes": ["peak_force_n"],
        "signals": {"quality_decision": ["hold", "release"], "observation_destination": "stage"},
        "successor": "LEAK_SUCCESSOR",
    }
    path.write_text(yaml.safe_dump(module))
    return context


def test_owner_evidence_and_predicate_domain_are_unordered_and_reference_independent(tmp_path):
    context = independent_packet(tmp_path)
    def packet(c):
        return route_inference_packet("compare coupon peak loads", blind_context(tmp_path, Catalog(), c))
    result = packet(context)
    cap = result["inputs"]["capabilities"]["sample"]
    assert cap["evidence_inputs"] == ["batch.specification", "coupon.report"]
    assert cap["evidence_outputs"] == ["peak_force_n"]
    assert cap["predicates"] == [
        "observation_destination:complete", "observation_destination:error", "observation_destination:sample",
        "quality_decision:hold", "quality_decision:release",
    ]
    altered = deepcopy(context)
    graph = altered["graphs"][0]
    graph.update(editor={"default_connections": [["complete", "sample"]]}, id="an_unrelated_configuration")
    graph["stages"] = dict(reversed(list(graph["stages"].items())))
    graph["stages"]["sample"]["next"] = [{"to_stage": "idle"}]
    assert packet(altered) == result
    assert "LEAK" not in json.dumps(result)
    assert "previous_agent_design" not in result


def test_new_wire_offers_scoped_conditions_and_never_suggests_legacy_placeholder(tmp_path):
    ctx = independent_packet(tmp_path)
    inputs = blind_context(tmp_path, Catalog(), ctx)
    schema = inverse_route_response_schema(inputs).schema
    connect = schema["$defs"]["Connect"]["properties"]
    assert connect["when"]["anyOf"][0]["enum"] == inputs["capabilities"]["sample"]["predicates"]
    assert "default_route" in connect and "requested" not in json.dumps(connect["when"])
    assert "when=requested" not in route_inference_packet("plan", inputs)["instruction"]
    assert "next_stage:equipment" not in route_inference_packet("plan", inputs)["instruction"]
    assert (inverse_route_response_schema({"capabilities":{"sensor":{}}, "roles":{"entry":"idle","success":"done"}})
            .schema["$defs"]["Connect"]["properties"]["when"] == {"type":"null"})


def test_installed_measurement_and_evidence_owners_expose_results_without_revealing_edges():
    modules = Path(__file__).resolve().parents[2] / "graphs/modules"
    def plan(stage):
        return yaml.safe_load((modules / stage / "module.yaml").read_text())["module"]["io_contract"]["planning"]
    assert "utm_data_ready.v1" in plan("equipment")["writes"]
    assert "bo_observation.v1" in plan("analysis")["writes"]
    assert "latest_analysis" in plan("knowledge")["reads"]
    assert {"next_design_request.v1"} <= set(plan("bo")["writes"])
    assert set(plan("guardian")["signals"]["guardian_decision"]) == {"continue","error","stop"}
    assert plan("vision")["signals"]["next_stage"] == "stage"
    for stage in ("specimen","vision","manipulation","equipment","design","knowledge","bo","guardian","analysis"):
        assert set(plan(stage)) <= {"reads","writes","signals"}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "vllm"])
@pytest.mark.parametrize(("finish","refusal"), [
    ("length", None), ("content_filter", None), (None, None), ("stop", "refused"),
])
async def test_incomplete_or_refused_provider_reply_cannot_become_a_review(provider, finish, refusal, planning_clients):
    ctx, calls, replies = planning_clients
    choice = replies[provider]["choices"][0]
    choice["finish_reason"] = finish
    choice["message"].update(
        content=json.dumps({"kind":"clarify", "steps":[], "language":"en", "summary":"Choose the test load."}),
        refusal=refusal,
    )
    with primary_planning_backend(provider):
        with pytest.raises(ValueError, match="complete route"):
            await OrchestratorAgent().propose_experiment_route(ctx, request="Design a study", inputs={})
    assert len(calls) == 1
