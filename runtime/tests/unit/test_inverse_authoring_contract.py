"""The answer key, presentation history and receipts are private to post-inference alignment."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.inverse_authoring import blind_context, scoped_setup


class Catalog:
    def modules(self):
        return (SimpleNamespace(agent_name="sample_agent", describe=lambda: {
            "capabilities": ["compression"], "contract_version": "measurement.v1",
            "configuration": {"inputs": ["State.sample"], "draft": "LEAK_CONFIGURATION"},
            "stage_order": "LEAK_DESCRIPTION",
        }),)

    def active_names(self):
        return self.names()

    def names(self):
        return ["sample_agent"]


def fixture(tmp_path):
    folder = tmp_path / "graphs/modules/sample"
    folder.mkdir(parents=True)
    (folder / "module.yaml").write_text("""
module:
  id: sample
  handler: agent.sample_agent
  io_contract:
    input: State.sample
    produces: [curve.v1]
  orchestration_contract:
    result: {required: [curve]}
  execution_graph:
    edges: [{source: LEAK_FROM, target: LEAK_TO}]
  notes: [LEAK_MODULE_NOTES]
""")
    stages = {"sample": {"owner": "sample_agent", "next": [{"to_stage":"LEAK_NEXT"}]},
              "idle":{"owner":None},"complete":{"owner":None},"error":{"owner":None}}
    context = {"graphs":[{"id":"LEAK_GRAPH_ID", "name":"LEAK_GRAPH_NAME","version":"LEAK_VERSION","digest":"LEAK_GRAPH_HASH",
                          "editor":{"default_connections":[["LEAK_SOURCE","LEAK_TARGET"]]}, "stages":stages}],
               "study_references":{}, "metric_protocols":{"peak_n":{"unit":"N","method":"peak.v1","requires":["curve"],
                                            "source_owners":["LEAK_OWNER_ORDER"],"notes":"LEAK_METRIC"}},
               "owner_reports":{"sample_agent":{"sample.measure":{"status":"busy", "quantity":"force", "units":["N"],
                                          "source":"LEAK_SOURCE","receipt":"LEAK_DIGEST"}}},
               "objective":{"metrics":[{"metric":"peak_n","unit":"N","protocol":{"method":"peak.v1","saved_actions":"LEAK_ACTION"},
                                        "analysis_source":"LEAK_PATH"}],"sha256":"LEAK_GOAL"},
               "previous":{"steps":["LEAK_STEPS"],"actions":"LEAK_LAST_ANSWER"},
               "history":"LEAK_PRIOR_ROUTE","device_health":{"private":"LEAK_HEALTH"}}
    return context


def test_only_local_contracts_and_current_readiness_are_visible(tmp_path):
    original = fixture(tmp_path)
    projected = blind_context(tmp_path, Catalog(), original, setup={"specimen_size_mm":[30,30,30],
                             "previous":{"graph_id":"LEAK_SETUP"},"notes":"LEAK_SETUP_TEXT"})
    assert "LEAK" not in json.dumps(projected)
    stage = projected["capabilities"]["sample"]
    assert "compression" in stage["operations"]
    assert "State.sample" in stage["inputs"] and "curve" in stage["outputs"] and "curve.v1" in stage["outputs"]
    assert stage["availability"]["sample.measure"] == {"status":"busy","quantity":"force","units":["N"]}
    assert projected["setup"] == {"specimen_size_mm":[30,30,30]}
    assert projected["metric_protocols"]["peak_n"]["requires"] == ["curve"]
    assert projected["objective"]["metrics"] == [{"metric":"peak_n","unit":"N","method":"peak.v1"}]


def test_topology_and_order_permutation_produce_identical_provider_bytes(tmp_path):
    context = fixture(tmp_path)
    changed = deepcopy(context)
    g = changed["graphs"][0]
    g["id"] = "another-template"
    g["editor"]["default_connections"] = [["terminal","start"],["start","terminal"]]
    g["stages"] = dict(reversed(list(g["stages"].items())))
    g["stages"]["sample"]["next"] = [{"to_stage":"complete"}]
    changed["graphs"].insert(0, deepcopy(g))
    changed["previous"] = {"summary":"reveal other route", "ide_edit":{"actions":[]}}
    def encoded(c):
        return json.dumps(blind_context(tmp_path, Catalog(), c), ensure_ascii=False)
    assert encoded(changed) == encoded(context)


def test_conflicting_owner_identity_cannot_be_blindly_resolved(tmp_path):
    context = fixture(tmp_path)
    other = deepcopy(context["graphs"][0])
    other["stages"]["sample"]["owner"] = "different_agent"
    context["graphs"].append(other)
    with pytest.raises(ValueError, match="Ambiguous"):
        blind_context(tmp_path, Catalog(), context)


def test_setup_does_not_forward_arbitrary_nested_values():
    assert scoped_setup({"geometry_request":{"compression_window_mm":[0,15],"instructions":"LEAK"},
                         "archived_plan":{"angle_deg":35},"material":"first start LEAK",
                         "objective_direction":"maximize"}) == {"compression_window_mm":[0,15],"objective_direction":"maximize"}
    with pytest.raises(ValueError):
        scoped_setup({"specimen_size_mm":[30,{"notes":"LEAK"},30]})
    with pytest.raises(ValueError):
        scoped_setup({"compression_window_mm":[0,10], "geometry_request":{"compression_window_mm":[0,20]}})


def test_study_exposes_measurement_not_the_reference_answer_or_future_observations(tmp_path):
    context = fixture(tmp_path)
    history = {"case":"coupon", "parameter_bounds_mm":{"diameter_mm":[5,8]},
               "historical_observation":{"metric_id":"peak_force_N","unit":"N","outcomes":[666]},
               "sources":[{"path":"LEAK_SOURCE","sha256":"LEAK_SHA"}],"notes":"LEAK_NOTE"}
    context["study_references"] = {"S-001":{"method":"peak.v1", "history":history,
             "title":"LEAK_PAST_PLAN","replay_choice":{"source_graph":{"id":"LEAK_GRAPH_ID","order":["LEAK"]}}}}
    projected = blind_context(tmp_path,Catalog(),context,setup={"diameter_bounds_mm":[5,7]})
    assert projected["studies"]["S-001"] == {
        "geometry":"coupon","parameter_bounds_mm":{"diameter_mm":[5,8]},"metric":"peak_force_n",
        "unit":"N","method":"peak.v1"}
    assert projected["setup"] == {"diameter_bounds_mm":[5,7]}
    assert "LEAK" not in json.dumps(projected) and "666" not in json.dumps(projected)


def test_unknown_readiness_and_unregistered_owner_cannot_authorize(tmp_path):
    context = fixture(tmp_path)
    context["owner_reports"]["sample_agent"]["sample.measure"]["status"] = "LEAK_READY"
    context["graphs"][0]["stages"]["missing"] = {"owner":"missing_agent"}
    projected = blind_context(tmp_path,Catalog(),context)
    assert set(projected["capabilities"]) == {"sample"}
    assert projected["capabilities"]["sample"]["availability"]["sample.measure"]["status"] == "unknown"


def test_setup_uses_installed_design_schema_and_excludes_free_text():
    options = {"design_defaults":{"orientation_deg":0.0,"flat_faces":False,"memo":"LEAK_DEFAULT"},
               "geometries":["coupon"]}
    assert scoped_setup({"orientation_deg":-15,"flat_faces":False,"memo":"LEAK",
                         "initial_design_size":4,"geometry_type":"coupon"},**options) == {
        "orientation_deg":-15,"flat_faces":False,"initial_design_size":4,"geometry_type":"coupon"}
    with pytest.raises(ValueError):
        scoped_setup({"geometry_type":"arbitrary free text"},**options)


def test_disabled_agent_is_not_offered_to_the_planner(tmp_path):
    context = fixture(tmp_path)

    class Disabled(Catalog):
        def active_names(self):
            return []

    assert "sample" not in blind_context(tmp_path, Disabled(), context)["capabilities"]
