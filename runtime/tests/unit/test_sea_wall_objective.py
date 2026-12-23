"""SEA is a mass-normalized observation, not volumetric energy density."""
import pytest

from agents.analysis.agent import AnalysisAgent
from agents.bo.agent import BOAgent
from agents.design.agent import DesignAgent
from app.controller import MainController
from orchestrator.state import Mode, OrchestratorState
from utils.research_objective import SEA_METRIC, uses_sea


def test_sea_name_is_not_matched_inside_research():
    assert uses_sea({}, "maximize SEA")
    assert not uses_sea({}, "research compression")
    assert MainController._extract_objective_from_text("maximize SEA")[0] == "maximize_energy_absorption_per_mass"


@pytest.mark.parametrize("offset_N", [0.0, 100.0])
def test_sea_is_energy_in_joules_divided_by_grams(offset_N):
    # The 0–200 N ramp after zeroing spans exactly 50% strain. Additional
    # travel changes the whole-curve peak, leaving this integral at 1 J.
    curve = [{"displacement_mm": 4.0 + x, "force_N": offset_N + 20.0 * x} for x in range(16)]
    metrics = AnalysisAgent()._metrics(curve, {
        "cross_section_area_mm2": 100, "gauge_length_mm": 20, "mass_g": 2,
        "planned_end_displacement_mm": 15.0,
    })
    assert metrics["curve_quality"]["ok"]
    assert metrics["peak_force_N"] == pytest.approx(offset_N + 200.0)
    assert metrics["full_curve_peak_force_N"] == pytest.approx(offset_N + 300.0)
    assert metrics["energy_absorption_50pct_mJ"] == pytest.approx(1000.0)
    assert metrics[SEA_METRIC] == pytest.approx(0.5)


def test_constant_offset_cannot_supply_a_positive_sea_observation():
    curve = [{"displacement_mm": float(x), "force_N": 100.0} for x in range(11)]
    metrics = AnalysisAgent()._metrics(curve, {
        "cross_section_area_mm2": 100, "gauge_length_mm": 20, "mass_g": 2,
    })
    assert metrics[SEA_METRIC] == 0.0
    assert not metrics["curve_quality"]["ok"]
    assert "no_positive_force" in metrics["curve_quality"]["warnings"]


def test_anl_bo_and_design_use_same_sea_metric():
    state = OrchestratorState(run_id="sea-unit", experiment_id="sea-unit", mode=Mode.TEST,
        active_goal="maximize SEA", current_experiment_spec={
            "wall_thickness_mm": 1.2, "cell_size_mm": 7.5, "gyroid_parameterization": "wall_cell_v1"})
    result = AnalysisAgent()._handoff_payloads(state=state,
        analysis={"ok": True, "quality_gate": {"ok_for_metrics": True}},
        metrics={SEA_METRIC: 0.5, "energy_density_50pct_MJ_per_m3": 99.0},
        source_meta={"source": "synthetic_fixture", "fidelity": "synthetic"}, equipment_result={})
    observation = result["bo_observation"]
    assert observation["metric_name"] == SEA_METRIC
    assert observation["objective_score"] == 0.5
    assert observation["unit"] == "J/g"
    assert observation["fidelity"] == "synthetic"
    assert BOAgent._objective_from_state(state, {})["metric_name"] == SEA_METRIC
    assert DesignAgent()._objective_contract(state, {})["primary_metric"] == SEA_METRIC
    agent = AnalysisAgent()
    metrics = {SEA_METRIC: 0.5, "energy_density_50pct_MJ_per_m3": 99.0}
    assert agent._reported_objective(state, metrics, None) == observation["objective_score"]
    assert agent._reported_objective(state, metrics, {}) == 0.5
    assert agent._reported_objective(state, metrics, {"objective_hash": "bound", "score": 7.0}) == 7.0
    assert agent._reported_objective(state, {}, None) is None
