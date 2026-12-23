"""Planning and post-Design views must describe the same supplied specimen."""
import pytest

from orchestrator.route_projection import experiment
from orchestrator.state import Mode, OrchestratorState, Stage
from orchestrator.supervisor import build_orchestration_plan


def initial(printer):
    state = OrchestratorState(run_id="r", experiment_id="e", mode=Mode.LIVE, active_goal="compression")
    state.run_metadata["orchestrator_planning_boundary"] = dict(
        key="r:planning-design:plan", task_id="plan", experiment_id="e", goal=state.active_goal,
        status="reviewing", workcell_review_required=True,
        constraints=dict(existing_specimen=True, printer_profile_id=printer, specimen_size_mm=[50]*3))
    return state


@pytest.mark.parametrize("printer,side", [("425", "left"), ("450", "right")])
def test_first_orchestrator_review_and_materialized_route_agree(printer, side):
    state = initial(printer)
    before = state.model_dump()
    early = build_orchestration_plan(state=state, route_override=["design", "specimen", "vision"])
    assert early["experiment"]["specimen_source"] == "existing"
    assert early["route"][1]["purpose"] == "prepare_existing"
    assert "specimen_fabricated" not in early["route"][1]["required_outputs"]
    assert not {"specimen.stl", "specimen.gcode"}.intersection(early["expected_artifacts"])
    assert early["serial_physical_actions"] == ["printer.lower_bed", "robot.observe_pickup"]
    assert state.model_dump() == before

    state.stage = Stage.SPECIMEN
    state.run_metadata["orchestrator_design_contract"] = dict(run_id="r", phase="existing_specimen")
    state.current_experiment_spec = dict(existing_specimen=True, specimen_id="s", printer_profile_id=printer,
        mtc_task={"task_id": f"printer-scale-utm-{side}"}, cas_scale={"profile_id": "scale"})
    route = ["specimen", "vision", "manipulation", dict(stage="vision", purpose="placement_verification"),
             "equipment", dict(stage="manipulation", purpose="removal"),
             dict(stage="vision", purpose="clearance_verification")]
    plan = build_orchestration_plan(state=state, route_override=route)
    assert plan["serial_physical_actions"] == early["serial_physical_actions"] + [
        "scale.zero", "robot.pick_to_scale", "scale.measure", "robot.scale_to_utm",
        "vision.verify_placement", "equipment.utm_start_test", "robot.utm_to_discard", "vision.verify_clearance"]


@pytest.mark.parametrize("changes", [
    {"key": "old:planning-design:plan"}, {"task_id": "different"}, {"experiment_id": "other"},
    {"goal": "other"}, {"constraints": {"existing_specimen": "true"}}, {"constraints": None},
    {"constraints": {"printer_profile_id": "425", "post_print_action": "lower_bed"}},
])
def test_unrelated_or_printed_lower_bed_stays_on_fabrication_and_separate_vision(changes):
    state = initial("425")
    state.run_metadata["orchestrator_planning_boundary"].update(changes)
    plan = build_orchestration_plan(state=state, route_override=["specimen", "vision"])
    assert plan["experiment"]["specimen_source"] == "design"
    assert plan["serial_physical_actions"] == ["printer.start_or_virtual_bridge", "vision.verify_print_or_fixture_state"]
    assert "specimen.gcode" in plan["expected_artifacts"]


def test_initial_projection_does_not_override_design_or_a_later_cycle():
    state = initial("450")
    state.run_metadata["orchestrator_design_contract"] = dict(run_id="r", phase="catalog_request")
    assert experiment(state)["specimen_source"] == "design"
    state.run_metadata.pop("orchestrator_design_contract")
    state.current_experiment_spec = dict(specimen_id="new")
    assert experiment(state)["specimen_source"] == "design"
    state.current_experiment_spec = {}
    state.loop_count = 1
    assert experiment(state)["specimen_source"] == "design"
