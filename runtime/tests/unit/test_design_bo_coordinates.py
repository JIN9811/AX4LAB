"""A BO score belongs to the measured specimen, even after a space edit."""
from types import SimpleNamespace

import pytest

from agents.bo.agent import BOAgent
from mcp_tools.experiment_tools import register_experiment_tools
from mcp_tools.tool_registry import ToolRegistry
from orchestrator.state import Mode, OrchestratorState, Stage


SPACE = {**BOAgent.DEFAULT_PARAMETER_SPACE, "cell_size_mm": [8.0]}
POINT = {"cell_size_mm": 8.0, "wall_thickness_mm": 0.9, "gyroid_parameterization": "wall_cell_v1"}
METRIC = "energy_density_50pct_MJ_per_m3"


@pytest.mark.parametrize("space, point", [
    (SPACE, {**POINT, "cell_size_mm": 6.0}),
    (SPACE, {key: value for key, value in POINT.items() if key != "cell_size_mm"}),
    ({**BOAgent.DEFAULT_PARAMETER_SPACE, "wall_thickness_mm": [1.0]}, POINT),
    (SPACE, {**POINT, "bottom_cap_enabled": False}),
    (SPACE, {**POINT, "geometry_type": "bcc"}),
])
def test_incompatible_fixed_coordinates_never_inherit_a_score(space, point):
    prior = {"observation_id": "old", "score": 0.42, "parameters": point}
    assert BOAgent._project_priors_to_space([prior], space) == []


def test_derived_tpms_level_does_not_discard_a_matching_measurement():
    prior = {"observation_id": "same", "score": 0.42,
             "parameters": {**POINT, "tpms_thickness": 0.32, "relative_density": 0.4}}
    record, = BOAgent._project_priors_to_space([prior], SPACE)
    assert record["observation_id"] == "same"
    assert record["score"] == 0.42
    assert record["parameters"]["cell_size_mm"] == 8.0
    assert prior["parameters"]["tpms_thickness"] == 0.32


def test_changing_fixed_cell_does_not_advance_lhs():
    state = OrchestratorState(run_id="bo-space", experiment_id="e", mode=Mode.TEST,
                              run_metadata={"bo_settings": {"parameter_space": SPACE}})
    first = BOAgent.initial_design_request(state)
    state.experiment_evaluations.append({
        "source": "analysis_agent", "evaluation_id": "old", "metric_name": METRIC,
        "metrics": {METRIC: 0.42}, "parameters": {**first["constraints"], "cell_size_mm": 6.0},
    })
    assert BOAgent.initial_design_request(state)["index"] == 1


@pytest.mark.asyncio
async def test_incompatible_handoff_is_traced_and_blocks_optimization(tmp_path):
    state = OrchestratorState(run_id="bo-space", experiment_id="e", mode=Mode.TEST, stage=Stage.BO,
        latest_analysis={"bo_handoff": {
            "observation_id": "measured-at-6", "metric_name": METRIC, "observed_metrics": {METRIC: 0.42},
            "ok_for_bo": True, "parameters": {**POINT, "cell_size_mm": 6.0},
        }})
    ctx = SimpleNamespace(tools=ToolRegistry(), force_real_llm_in_test=False, artifact_run_root=tmp_path)
    register_experiment_tools(ctx.tools)
    result = await BOAgent().run_with_settings(state, ctx, {"parameter_space": SPACE, "budget": 1})
    assert not result.success
    integrity = result.data["bo_result"]["observation_integrity"]
    assert integrity["accepted_count"] == 0
    rejection, = integrity["rejected"]
    assert rejection["observation_id"] == "measured-at-6"
    assert "cell_size_mm" in rejection["detail"]


@pytest.mark.asyncio
async def test_measurement_counts_exclude_the_current_design_and_successful_printer_setup(tmp_path):
    handoff = {"observation_id": "measured-at-8", "candidate_id": "sample-8", "metric_name": METRIC,
               "observed_metrics": {METRIC: 0.42}, "ok_for_bo": True, "parameters": POINT,
               "failure_tags": ["peak_at_curve_boundary"]}
    state = OrchestratorState(run_id="bo-counts", experiment_id="e", mode=Mode.TEST, stage=Stage.BO,
        current_experiment_spec={**POINT, "candidate_id": "sample-8"},
        latest_analysis={"bo_handoff": handoff}, experiment_evaluations=[{
            "evaluation_id": "printer-setup", "tool": "experiment.evaluate", "bridge": "printer",
            "ok": True, "status": "VIRTUAL_BAMBU_READY", "objective_score": .99, "parameters": {"cell_size_mm": 8.},
        }])
    ctx = SimpleNamespace(tools=ToolRegistry(), force_real_llm_in_test=False, artifact_run_root=tmp_path)
    register_experiment_tools(ctx.tools)
    result = await BOAgent().run_with_settings(state, ctx, {"parameter_space": SPACE, "budget": 8})
    assert result.success
    data = result.data["bo_result"]
    integrity = data["observation_integrity"]
    assert integrity["accepted_count"] == 1
    assert integrity["accepted_observation_ids"] == ["measured-at-8"]
    assert integrity["rejected"] == []
    assert data["decision"]["diagnostics"]["observation_count"] == 1
    assert data["prior_summary"]["measured_count"] == data["prior_summary"]["prior_count"] == 1
    assert data["prior_summary"]["failed_count"] == 0
    assert data["prior_summary"]["flagged_measurement_count"] == 1
    assert data["metadata"]["analysis_prior_count"] == 1
    assert state.experiment_evaluations[0]["evaluation_id"] == "printer-setup"


def test_unmeasurable_or_failed_fabrication_is_still_available_as_failure_evidence():
    state = OrchestratorState(run_id="bo-fail", experiment_id="e", mode=Mode.TEST, stage=Stage.BO,
        experiment_evaluations=[{"evaluation_id": "failed", "tool": "experiment.evaluate", "bridge": "printer",
            "ok": False, "status": "error", "failure_tags": ["bad_mesh"], "parameters": POINT}])
    record, = BOAgent._prior_evaluations_from_state(state)
    assert record["ok_for_bo"] is False and "bad_mesh" in record["failure_tags"]
    assert "score" not in record
