"""Conversation/controller adapters exercise the same contracts as DesignAgent."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.design.agent import DesignAgent
from app.controller import MainController
from app.planning_dialogue import ResearchDialogue, missing_inputs
from orchestrator.state import Mode, OrchestratorState


def controller(tmp_path):
    c = MainController.__new__(MainController)
    c._state = OrchestratorState(run_id="catalog-intake", experiment_id="catalog-intake", mode=Mode.LIVE)
    c._paths = SimpleNamespace(memory_root=tmp_path)
    c._planning_session_id = "isolated-inputs"
    c._deps = SimpleNamespace(agent_registry=SimpleNamespace(get=lambda _: DesignAgent()), paths=c._paths)
    return c


def source(**changes):
    return {"geometry_type": "spinodoid", "specimen_size_mm": [20, 25, 30],
            "geometry_parameters": {"solid_fraction": .35}, "material": "PLA", **changes}


def test_controller_publishes_family_request_before_legacy_gyroid_bo(tmp_path):
    c = controller(tmp_path)
    c._state.run_metadata.update(bo_recommended_constraints={"cell_size_mm":999, "wall_thickness_mm":999},
                                next_design_request={"constraints":{"cell_size_mm":999}})
    admitted = c._publish_orchestrator_design_contract(source(), cycle_index=1, total_cycles=1)
    contract = c._state.run_metadata["orchestrator_design_contract"]
    assert contract["geometry_request"]["geometry_id"] == "spinodoid"
    assert contract["geometry_request"]["parameters"]["solid_fraction"] == .35
    assert contract["geometry_request"]["specimen_size_mm"] == [20.,25.,30.]
    assert contract["status"] == "ready"
    effective = c._design_constraints_for_cycle(admitted)
    assert "wall_thickness_mm" not in effective
    assert effective["geometry_request"] == contract["geometry_request"]
    prepared = DesignAgent()._prepare_design_payload(
        OrchestratorState(run_id="catalog-intake", experiment_id="catalog-intake", mode=Mode.TEST,
            current_experiment_spec={"constraints": effective}, run_metadata=deepcopy(c._state.run_metadata)),
        SimpleNamespace(paths=c._paths))
    assert prepared["ranked"][0]["geometry_request"] == contract["geometry_request"]


def test_dialogue_exposes_catalog_shapes_and_family_fields(tmp_path):
    fields = ResearchDialogue(controller(tmp_path)).fields()
    assert {"spinodoid", "voronoi", "schwarz_p", "simple_cubic"} <= set(fields["geometry_type"]["enum"])
    assert fields["geometry_parameters"]["type"] == "dict"
    variants = fields["geometry_parameters"]["variants"]
    spinodoid = next(v for v in variants if v["geometry_id"] == "spinodoid")
    assert "solid_fraction" in {f["key"] for f in spinodoid["fields"]}
    assert "wall_thickness_mm" not in {f["key"] for f in spinodoid["fields"]}


def test_dialogue_accepts_grounded_shape_parameters_and_rejects_wrong_family(tmp_path):
    dialogue = ResearchDialogue(controller(tmp_path))
    dialogue.values = lambda: {"geometry_type": "spinodoid", "specimen_size_mm": [20,25,30]}
    result = dialogue._updates([{"field":"geometry_parameters", "value":{"solid_fraction":.35},
                                 "source_quote":"0.35"}], "밀도 0.35", "change_setup")
    assert result["geometry_parameters"] == {"solid_fraction":.35}
    with pytest.raises(ValueError):
        dialogue._updates([{"field":"geometry_parameters", "value":{"wall_thickness_mm":1},
                           "source_quote":"1"}], "1", "change_setup")


def test_explicit_gyroid_request_does_not_require_unrelated_bo_ranges():
    values = {"goal":"generate", "material":"PLA", "specimen_size_mm":[20,25,30],
              "geometry_type":"gyroid", "geometry_parameters":{"cell_size_mm":6, "wall_thickness_mm":1}}
    assert missing_inputs(values) == []


def test_planning_does_not_rewrite_catalog_geometry_into_legacy_fields(tmp_path):
    from workspaces.design.agent_inputs import resolve_agent_inputs
    c = controller(tmp_path)
    request = resolve_agent_inputs(source())["geometry_request"]
    base = {"candidate_id":"candidate", "specimen_id":"specimen", "candidate_fingerprint":"locked",
            "geometry_request":request, "geometry_type":"spinodoid", "specimen_size_mm":[20.,25.,30.],
            "orientation_deg":[0.,0.,0.], "material":"PLA", "geometry_receipt":{"identity":"unchanged"}}
    result = c._build_planning_spec(base_spec=base, constraints={"geometry_request":request})
    assert result["geometry_request"] == request
    assert result["candidate_fingerprint"] == "locked"
    assert result["specimen_id"] == "specimen"
    assert result["geometry_receipt"] == base["geometry_receipt"]
    assert "wall_thickness_mm" not in result
    message = c._format_design_cycle_message(experiment_spec=result, previous_spec=None, cycle_index=1, total_cycles=1)
    assert "spinodoid" in message and "solid_fraction" in message
    display = c._planning_display_spec(result)
    assert display["geometry_request"] == request


def test_planning_rejects_geometry_changes_after_generation(tmp_path):
    from workspaces.design.agent_inputs import resolve_agent_inputs
    c = controller(tmp_path)
    request = resolve_agent_inputs(source())["geometry_request"]
    base = {"geometry_request":request, "geometry_type":"spinodoid", "specimen_size_mm":[20.,25.,30.], "material":"PLA"}
    with pytest.raises(ValueError, match="generated|locked"):
        c._build_planning_spec(base_spec=base, constraints={"specimen_size_mm":[10,10,10]})


def test_test_cap_policy_cannot_modify_verified_catalog_request(tmp_path):
    c = controller(tmp_path)
    spec = {"geometry_request":{"geometry_id":"spinodoid"}, "test_mode_autofill":True}
    assert c._apply_test_cycle_surface_cap_policy(spec, cycle_index=1) == spec


def test_catalog_readiness_uses_request_dimensions_and_preserves_envelope(tmp_path):
    from workspaces.design.agent_inputs import resolve_agent_inputs
    c = controller(tmp_path)
    c._planning_messages = []
    c.planning_messages_page = lambda **_: {"messages": []}
    req = resolve_agent_inputs(source())["geometry_request"]
    ready = c._planning_design_handoff_readiness(goal="Compare SEA", constraints={
        "geometry_request": req, "material":"PLA", "max_specimen_size_mm":[30,30,30]})
    assert ready["missing"] == []
    assert ready["constraints"]["specimen_size_mm"] == [20.,25.,30.]
    assert ready["constraints"]["max_specimen_size_mm"] == [30,30,30]


def test_catalog_geometry_beats_generic_metamaterial_word():
    result = MainController._extract_geometry_or_domain_from_text("spinodoid metamaterial")
    assert result["geometry_type"] == "spinodoid"


def test_republishing_partial_family_inputs_is_idempotent(tmp_path):
    c = controller(tmp_path)
    admitted = c._publish_orchestrator_design_contract(source(), cycle_index=1, total_cycles=2)
    again = c._publish_orchestrator_design_contract(admitted, cycle_index=1, total_cycles=2)
    assert again["geometry_request"] == admitted["geometry_request"]


def test_scalar_z_rotation_matches_normalized_catalog_request(tmp_path):
    c = controller(tmp_path)
    admitted = c._publish_orchestrator_design_contract(source(orientation_deg=15.), cycle_index=1, total_cycles=1)
    base = {"geometry_request":admitted["geometry_request"], "material":"PLA"}
    assert c._build_planning_spec(base_spec=base, constraints=admitted)["geometry_request"] == base["geometry_request"]


def test_catalog_experiment_domain_routes_like_geometry_type():
    from workspaces.design.agent_inputs import resolve_agent_inputs
    request = resolve_agent_inputs({"experiment_domain":"voronoi", "specimen_size_mm":[20,25,30]})
    assert request["geometry_request"]["geometry_id"] == "voronoi"


def test_dialogue_pins_selected_profile_revision_and_rejects_later_changes(tmp_path):
    from workspaces.design.profiles import Store
    from workspaces.design.agent_inputs import resolve_agent_inputs
    store = Store(tmp_path / "design_workspace")
    data = deepcopy(store.data)
    data["profiles"]["saved"] = {"id":"saved", "name":"Spinodoid", "revision":1,
        "request":resolve_agent_inputs(source())["geometry_request"]}
    store.save(data)
    d = ResearchDialogue(controller(tmp_path))
    d.values = lambda: {}
    selected = d._updates([{"field":"design_profile_id", "value":"saved", "source_quote":"saved"}],
                          "Use saved", "change_setup")
    assert selected["design_profile_revision"] == 1
    data["profiles"]["saved"]["revision"] = 2
    store.save(data)
    d.values = lambda: selected
    with pytest.raises(ValueError, match="revision"):
        d._updates([], "Confirm", "confirm_pending")


def test_supervisor_checks_catalog_inputs_without_requiring_gyroid_fields(tmp_path):
    from orchestrator.supervisor import build_orchestrator_parallel_check
    from workspaces.design.agent_inputs import resolve_agent_inputs
    c = controller(tmp_path)
    req = resolve_agent_inputs(source())["geometry_request"]
    c._state.current_experiment_spec = {"geometry_request":req, "geometry_type":"spinodoid",
                                        "specimen_size_mm":[20.,25.,30.]}
    result = build_orchestrator_parallel_check(state=c._state, check_id="bo.constraint_sanity_check")
    assert result["status"] == "ok"


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_normal_dialogue_persists_family_inputs_for_existing_design_handoff(monkeypatch):
    import json
    from app.bootstrap import load_runtime
    c = load_runtime()
    c._bind_planning_session(None)
    d = ResearchDialogue(c)
    inputs = source(goal="Compare SEA")
    message = "Compare SEA PLA spinodoid 20 25 30 solid_fraction 0.35"
    async def model(*, prompt):
        packet = json.loads(prompt)
        assert "spinodoid" in packet["input_contract"]["geometry_type"]["enum"]
        return SimpleNamespace(text=json.dumps({"action":"review", "answer":"Review the specified spinodoid design.",
            "language":"en", "updates":[{"field":k, "value":v, "source_quote":message}
                                           for k,v in inputs.items()]}), model="fixture", raw={}), "ok"
    monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
    result = await d.turn(message, intent="change_setup")
    assert result["ok"], d.last_error
    assert d.values() == inputs
    ready = c._planning_design_handoff_readiness(goal=inputs["goal"], constraints=d.values())
    assert not ready["missing"]
    admitted = c._publish_orchestrator_design_contract(ready["constraints"], cycle_index=1, total_cycles=1)
    c._state.current_experiment_spec = {"constraints":admitted}
    prepared = DesignAgent()._prepare_design_payload(c._state, c._deps.agent_context)
    request = prepared["ranked"][0]["geometry_request"]
    assert request["geometry_id"] == "spinodoid"
    assert request["parameters"]["solid_fraction"] == .35
    assert request["specimen_size_mm"] == [20,25,30]
    assert not c._planning_handoff_task
