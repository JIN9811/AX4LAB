"""New plans can choose only the fixed entry and the observation sources actually delivered."""
from agents.core.orchestrator.experiment_route import InferredRoute, inverse_route_response_schema, route_inference_packet


def scope():
    return {"roles":{"entry":"bench_setup", "success":"done", "failure":"error", "guard":"review"},
            "capabilities":{"test_load":{"evidence_outputs":["force"],"evidence_inputs":["coupon"]}},
            "metric_protocols":{"peak_load":{"method":"peak.v1", "unit":"N"}},
            "studies":{"paper":{"historical_campaign":{"completed_observations":15}}},
            "equipment":{"devices":[]}}


def test_new_plan_uses_scoped_entry_and_only_materialized_seed_sources():
    packet = route_inference_packet("Compare flexural coupons", scope())
    schema = packet["response_schema"]
    assert schema["$defs"]["DesignBasis"]["properties"]["initial_observations"]["enum"] == ["new", "none"]
    empty, steps = schema["properties"]["steps"]["anyOf"]
    assert empty == {"const": []}
    prefix = steps["prefixItems"][0]
    entry = schema["$defs"][prefix["$ref"].rsplit("/", 1)[1]]
    assert entry["properties"]["stage"] == {"const":"bench_setup"}
    assert steps["items"] == {"$ref":"#/$defs/Step"}
    assert set(schema["$defs"]["Step"]["properties"]["stage"]["enum"]) == {
        "bench_setup","review","done","error","test_load"
    }
    assert packet["observation_data"]["admitted_row_datasets"] == []


def test_empty_inventory_cannot_publish_a_plan_or_claim_an_existing_dataset():
    schema = inverse_route_response_schema({"roles":{}, "capabilities":{}}).schema
    assert schema["properties"]["steps"] == {"const":[]}
    assert schema["properties"]["kind"] == {"const":"clarify"}
    assert schema["$defs"]["DesignBasis"]["properties"]["initial_observations"]["enum"] == ["new","none"]


def test_old_receipt_keeps_its_historical_seed_and_unframed_itinerary_when_read():
    old = {"kind":"plan","language":"en","summary":"Historical draft","steps":[{"stage":"read","purpose":"measure"}],
           "graph_edit":{"title":"old","actions":[{"op":"add_node","stage":"read","purpose":"measure"}]},
           "protocol":{"question":"Load?","factors":[],"comparison":"within coupon","endpoints":[
               {"metric":"force","unit":"N","stage":"read"}],"sampling":"old rows","replicates":None,"limitations":[]},
           "design_basis":{"sampling_mode":"fixed","initial_observations":"available_rows","handoffs":[]}}
    decoded = InferredRoute.model_validate(old)
    assert decoded.design_basis.initial_observations == "available_rows" and decoded.steps[0].stage == "read"
