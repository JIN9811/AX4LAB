"""Exercise owner handoff, discrete and differentiable cost-aware acquisition."""

import json
import math
from types import SimpleNamespace

import pytest

from agents.bo.catalog_search import _space
from experiments.benchmark import run_benchmark
from learning.bo_cost import cost_options, run_cost_options
from learning.bo_parameter_space import BOParameterSpace
from learning.botorch_backend import propose_next, supports_pending_trend

COST = {"mode": "cost_aware"}


def solve(*, domain=None, costs=None, settings=COST, **kwargs):
    return propose_next(
        parameter_space=domain or _space({"parameter": "count", "bounds": [0, 4]}, "integer"),
        observations=[
            {"parameters": {"count": level}, "score": score}
            for level, score in [(0, 1.0), (2, 0.3), (4, 1.0)]
        ],
        cost_samples=costs,
        optimization=settings,
        num_restarts=3,
        raw_samples=32,
        fit_max_iter=10,
        **kwargs,
    )


def samples(metric, low, high):
    return [{"parameters": {"count": i}, metric: v} for i, v in ((0, low), (4, high))]


@pytest.mark.parametrize(
    "metric,low,high",
    [
        ("print_s", 60.0, 540.0),
        ("material_g", 2.0, 14.0),
        ("failed", False, True),
    ],
)
def test_each_factor_changes_discrete_ranking_independently_without_changing_gp(metric, low, high):
    left = solve(costs=samples(metric, low, high))
    right = solve(costs=samples(metric, high, low))
    assert left.candidate == {"count": 1}
    assert right.candidate == {"count": 3}
    assert left.model["training_count"] == right.model["training_count"] == 3
    assert left.posterior == right.posterior
    detail = left.acquisition["cost_aware"]
    assert detail["sample_counts"][metric] == 2
    assert detail["performance_acquisition"] < detail["adjusted_acquisition"]
    assert len(detail["estimates"]) == 1
    assert left.optimizer["function"] == "enumerate_discrete"
    assert math.isfinite(detail["adjusted_acquisition"])


def test_missing_and_constant_costs_keep_original_acquisition_and_coordinates():
    plain = solve(settings=None)
    disabled = solve(settings={"mode": "performance_only"}, costs=samples("failed", True, False))
    assert plain.to_dict() == disabled.to_dict()
    rows = [
        *samples("print_s", 120.0, 120.0),
        *samples("material_g", 15.0, 20.0),
        {"parameters": {"count": -8}, "failed": True},
        {"parameters": {"count": 0}, "failed": False, "print_s": float("nan")},
        {"parameters": {"count": 4}, "failed": "false", "material_g": -1},
    ]
    inactive = solve(settings={**COST, "material_weight": 0.0}, costs=rows)
    detail = inactive.acquisition["cost_aware"]
    assert not detail["applied"]
    assert detail["sample_counts"] == {"print_s": 2, "material_g": 2, "failed": 1}
    assert inactive.candidate == plain.candidate
    assert inactive.acquisition["value"] == plain.acquisition["value"]
    assert inactive.posterior == plain.posterior
    json.dumps(inactive.to_dict(), allow_nan=False)


@pytest.mark.parametrize(
    "acquisition",
    [
        "expected_improvement",
        "uncertainty_sampling",
        "exploitation",
        "upper_confidence_bound",
        "exploration",
        "probability_of_improvement",
    ],
)
def test_costs_are_optimized_in_continuous_space_for_minimization(acquisition):
    space = BOParameterSpace.from_mapping({"count": [0.0, 4.0]})
    # Minimization produces a signed negative GP target. High cost must not
    # increase the desirability of a negative posterior mean.
    result = solve(
        domain=space,
        acquisition=acquisition,
        objective_direction="minimize",
        costs=samples("print_s", 1.0, 100.0),
        settings={**COST, "print_weight": 4.0},
    )
    assert result.acquisition["cost_aware"]["applied"]
    assert result.candidate["count"] < 2.0
    assert result.posterior["mean"] > 0.0
    assert all(math.isfinite(item) for item in result.projection["acquisition"])
    assert result.optimizer["function"] == "optimize_acqf"


def test_pending_acquisition_uses_capabilities_and_never_trains_on_costs_or_reservations():
    space = BOParameterSpace.from_mapping({"axis": [0.0, 1.0], "another": [-5.0, 2.0]})
    designs = space.lhs_points(5, seed=12)
    pending = designs[3:]
    assert supports_pending_trend(space, pending, "expected_improvement")
    result = propose_next(
        parameter_space=space,
        observations=[{"parameters": p, "score": float(i)} for i, p in enumerate(designs[:3])],
        pending=pending,
        pending_trend=True,
        optimization=COST,
        cost_samples=[
            {"parameters": p, "print_s": 10 + i, "failed": i == 2}
            for i, p in enumerate(designs[:3])
        ],
        num_restarts=2,
        raw_samples=16,
        fit_max_iter=10,
    )
    assert result.model["training_count"] == 3
    assert result.model["pending_count"] == 2
    assert result.candidate not in designs
    assert result.acquisition["class"] == "qLogExpectedImprovement"
    assert result.acquisition["cost_aware"]["applied"]
    assert "CenteredLinearKernel" in result.model["kernel"]
    json.dumps(result.to_dict(), allow_nan=False)


def test_benchmark_learns_costs_from_explicit_run_priors_and_keeps_deferred_candidate():
    payload = {
        "strategies": ["bo"],
        "sequential_only": True,
        "initial_design_size": 2,
        "parameter_space": {"geometry_type": ["fixture"], "count": [0, 1, 2, 3, 4]},
        "optimization": COST,
        "prior_evaluations": [
            {"parameters": {"count": p}, "score": score, "material_g": g}
            for p, score, g in [(0, 1.0, 90.0), (2, 0.3, 50.0), (4, 1.0, 10.0)]
        ],
    }

    def no_evaluation(request):
        raise AssertionError("A deferred proposal cannot perform a measurement")

    result = run_benchmark(payload, evaluator=no_evaluation)["strategies"]["bo"]
    step = result["surrogate_trace"][0]
    assert step["selected"]["cost_aware"]["sample_counts"]["material_g"] == 3
    assert (
        step["selected"]["parameters"]
        == result["results"][0]["parameters"]
        == {
            "geometry_type": "fixture",
            "count": 3,
        }
    )
    assert step["selected"]["score"] is None
    assert result["results"][0]["evaluation_deferred"]


def test_lightweight_benchmark_scores_using_same_cost_model():
    def select(costs):
        result = run_benchmark(
            {
                "strategies": ["bo"],
                "bo_backend": "lightweight_pool",
                "budget": 1,
                "optimization": COST,
                "acquisition": "uncertainty_sampling",
                "parameter_space": {"count": [0.0, 4.0]},
                "prior_evaluations": [{"parameters": {"count": 2.0}, "score": 0.1}],
                "cost_samples": costs,
            },
            evaluator=lambda req: {"objective_score": 0.2},
        )
        return result["strategies"]["bo"]["surrogate_trace"][0]["selected"]

    assert select(samples("print_s", 10.0, 20.0))["parameters"] == {"count": 0.0}
    assert select(samples("print_s", 20.0, 10.0))["parameters"] == {"count": 4.0}


def test_schedule_and_projected_evidence_are_run_scoped():
    rows = samples("print_s", 10.0, 20.0)
    state = SimpleNamespace(
        run_id="r",
        run_metadata={
            "workcell_schedule": {
                "run_id": "old",
                "optimization": COST,
                "cost_samples": rows,
            }
        },
    )
    assert not run_cost_options(state)
    state.run_metadata["workcell_schedule"]["run_id"] = "r"
    inputs = run_cost_options(state)
    rows.clear()
    assert len(inputs["cost_samples"]) == 2
    space = BOParameterSpace.from_mapping({"count": [0.0, 4.0], "family": ["pinned"]})
    foreign = {"parameters": {"count": 0.0, "family": "other"}, "failed": True}
    result = cost_options(space, COST, [foreign, *inputs["cost_samples"]])
    assert result["cost_samples"] == inputs["cost_samples"]


@pytest.mark.parametrize("integer", [True, False])
async def test_catalog_owner_uses_scheduled_costs_after_warmup_and_preserves_receipt(
    tmp_path, integer
):
    from tests.unit.test_catalog_search import accept, analyze, publish, run_owner, search

    controller, inputs, domain, _ = search(tmp_path, integer=integer)
    state = controller._state
    rows = []
    costs = []
    state.run_metadata["workcell_schedule"] = {
        "run_id": state.run_id,
        "optimization": COST,
        "cost_samples": costs,
    }
    for ordinal in (1, 2):
        _, contract = publish(controller, inputs, ordinal)
        analyze(state, contract, rows, score=ordinal * 0.1)
        costs.append(
            {"parameters": contract["geometry_request"]["parameters"], "print_s": ordinal * 120}
        )
        result = await run_owner(state, tmp_path)
        assert result.success, result.summary
        data = result.data["bo_result"]
        if ordinal == 1:
            assert not data["recommendation"]
        rows.append(data["catalog_observation"])
        accept(state, rows[-1])
    assert data["recommendation"]["cost_aware"]["applied"]
    view = controller._planning_display_bo_result(data)
    assert view["recommendation"]["cost_aware"]["sample_counts"]["print_s"] == 2
    _, following = publish(controller, inputs, 3)
    assert (
        following["geometry_request"]["parameters"][domain["parameter"]]
        == data["next_design_request"]["value"]
    )
    assert following["optimization"]["proposal"] == data["next_design_request"]["digest"]


async def test_numeric_test_owner_preserves_exact_cost_aware_selection(tmp_path):
    from agents.bo.agent import BOAgent
    from orchestrator.state import Mode, OrchestratorState, Stage
    from tests.unit.test_bo_agent import _add_completed_lhs_observations, _CtxStub

    state = OrchestratorState(run_id="cost", experiment_id="trial", mode=Mode.TEST, stage=Stage.BO)
    _add_completed_lhs_observations(state)
    state.run_metadata["workcell_schedule"] = {
        "run_id": state.run_id,
        "optimization": COST,
        "cost_samples": [
            {"parameters": {"cell_size_mm": 10.0, "wall_thickness_mm": w}, "print_s": s}
            for w, s in ((0.8, 120.0), (1.6, 600.0))
        ],
    }
    ctx = _CtxStub()
    ctx.artifact_run_root = tmp_path
    result = await BOAgent()._run_task(
        state,
        ctx,
        settings={
            "parameter_space": {"cell_size_mm": [5.0, 10.0], "wall_thickness_mm": [0.8, 1.6]},
            "num_restarts": 2,
            "raw_samples": 16,
        },
    )
    assert result.success, result.summary
    data = result.data["bo_result"]
    assert data["recommendation"]["cost_aware"]["applied"]
    assert (
        data["decision"]["optimizer_result"]["cost_aware"] == data["recommendation"]["cost_aware"]
    )
    assert data["recommendation"]["parameters"] == data["next_design_request"]["constraints"]


def test_cost_aware_compute_worker_preserves_candidate_and_reports_only_valid_inputs():
    from utils import compute_pool

    costs = [
        *samples("print_s", 30.0, 70.0),
        *samples("failed", False, True),
        {"parameters": {"count": 3}, "material_g": float("inf")},
    ]
    expected = solve(costs=costs)
    compute_pool.configure_compute_pool(1)
    try:
        actual = solve(costs=costs)
    finally:
        compute_pool.close_compute_pool()
    assert actual.candidate == expected.candidate
    assert actual.acquisition["cost_aware"]["sample_counts"] == {
        "print_s": 2,
        "material_g": 0,
        "failed": 2,
    }
    assert actual.acquisition["cost_aware"]["estimates"] == pytest.approx(
        expected.acquisition["cost_aware"]["estimates"]
    )
    assert actual.acquisition["value"] == pytest.approx(expected.acquisition["value"])


def test_cost_history_does_not_move_initial_design_or_count_as_performance_evidence():
    options = {
        "strategies": ["bo"],
        "sequential_only": True,
        "initial_design_size": 2,
        "parameter_space": {"count": [0.0, 4.0]},
    }
    reference = run_benchmark(options)["strategies"]["bo"]
    result = run_benchmark(
        dict(**options, optimization=COST, cost_samples=samples("print_s", 1.0, 80.0))
    )["strategies"]["bo"]
    assert result["results"] == reference["results"]
    step = result["surrogate_trace"][0]
    assert step["phase"] == "initial_design" and step["evaluated_points"] == []
    assert "cost_aware" not in step["selected"]


def test_benchmark_cost_settings_are_discoverable_without_executing_tools():
    from mcp_tools.operation_schemas import describe_tool
    from mcp_tools.tool_registry import ToolRegistry

    registry = ToolRegistry()
    registry.register("experiment.benchmark", dict)
    fields = describe_tool(registry, "experiment.benchmark")["inputSchema"]["properties"]
    controls = fields["optimization"]["properties"]
    assert set(controls["mode"]["enum"]) == {"performance_only", "cost_aware"}
    assert {"print_weight", "material_weight", "failure_weight"} <= controls.keys()
    assert {"parameters", "print_s", "material_g", "failed"} == fields["cost_samples"]["items"][
        "properties"
    ].keys()
