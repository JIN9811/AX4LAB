"""Real BoTorch posterior, caller-supplied synthetic observations and no solver runs."""

from copy import deepcopy

import pytest

from experiments.benchmark import run_benchmark
from experiments.multi_fidelity_strategy import CATALOG_SCHEMA, SEA_SCHEMA, STRATEGY
from learning.discrete_source_kg import choose
from workspaces.design.engine import request_sha256


def _packet(*, tire=False):
    grid = [-5, 0, 5] if tire else [1.2, 1.4, 1.6]
    return {
        "schema": CATALOG_SCHEMA,
        "condition_id": "synthetic-a",
        "geometry_request": {
            "module_id": "airless_tire_designer" if tire else "metamaterial_unit_cell_designer",
            "geometry_id": "airless_straight" if tire else "simple_cubic",
            "provider_version": "1.0.0",
        },
        "parameter": "endpoint_offset_deg" if tire else "strut_diameter_mm",
        "candidate_values": grid,
        "metric_id": "initial_stiffness_n_per_mm" if tire else "peak_force_n",
        "direction": "minimize",
        "costs": {"fem": 0.1, "fabrication": 0.2, "utm": 0.1},
        "remaining_budget": 0.3,
        "noise_sd": {"utm": 0.2, "fem": 1},
        "prior_scale": 10,
        "observations": [
            {
                "coordinate": grid[index],
                "value": y,
                "source": source,
                "provenance": "synthetic_" + source,
                "condition_id": "synthetic-a",
            }
            for index, y, source in [(0, 5, "utm"), (2, 8, "utm"), (0, 7, "fem"), (2, 10, "fem")]
        ],
    }


def _run(study):
    return run_benchmark(
        {"strategies": [STRATEGY], "multi_fidelity_study": study},
        evaluator=lambda *_: pytest.fail("A proposal cannot run a simulation"),
    )


@pytest.mark.parametrize("tire", [False, True])
def test_botorch_direction_changes_selection_but_preserves_metric_and_offset(tire):
    packet = _packet(tire=tire)
    before = deepcopy(packet)
    result = _run(packet)
    assert result["ok"], result
    assert packet == before
    low = result["strategies"][STRATEGY]
    high = _run(dict(packet, direction="maximize"))["strategies"][STRATEGY]
    assert low["target_means"] == pytest.approx(high["target_means"])
    assert low["target_sd"] == pytest.approx(high["target_sd"])
    assert low["fem_offset"] == high["fem_offset"] == 2.0
    assert low["recommended_value"] == packet["candidate_values"][0]
    assert high["recommended_value"] == packet["candidate_values"][-1]
    assert low["backend_active"] == "botorch" and low["provenance"] == "synthetic"
    assert low["domain_package"]["module_id"] == packet["geometry_request"]["module_id"]
    assert low["unit"] == ("N/mm" if tire else "N")
    assert low["parameter_unit"] == ("deg" if tire else "mm")
    assert {row["source"]: row["cost"] for row in low["scores"]} == {"fem": 0.1, "utm": 0.3}
    assert all(row["gain"] >= 0 for row in low["scores"])
    action = low["next"]
    assert action["coordinate"] == packet["candidate_values"][1]
    assert action["geometry_request"]["parameters"][packet["parameter"]] == action["coordinate"]
    assert action["request_sha256"] == request_sha256(action["geometry_request"])


def test_finite_grid_and_budget_limit_the_synthetic_proposal():
    packet = _packet()
    stopped = _run(dict(packet, remaining_budget=0.09))["strategies"][STRATEGY]
    assert stopped["stop"] == "budget" and stopped["next"] is None
    assert stopped["remaining_budget"] == 0.09
    limited = _run(dict(packet, remaining_budget=0.1))["strategies"][STRATEGY]
    assert limited["next"]["source"] == "fem"
    assert [s["source"] for s in limited["scores"]] == ["fem"]
    sparse = _run(dict(packet, observations=packet["observations"][:2]))["strategies"][STRATEGY]
    assert sparse["overlap_guard"] and sparse["next"]["source"] == "utm"


@pytest.mark.parametrize(
    "invalid",
    [
        {"parameter": "inactive"},
        {"candidate_values": [1.2, 1.2, 1.6]},
        {"candidate_values": [1.2, -2, 1.6]},
        {"candidate_values": [1.2, True, 1.6]},
        {"candidate_values": [1.2, float("inf"), 1.6]},
        {"candidate_values": [1.2, 1.4]},
        {"metric_id": "invalid"},
        {"direction": "lower"},
        {"remaining_budget": float("nan")},
        {"prior_scale": 0},
        {"widths_mm": [1, 2, 3]},
        {"remaining_budget": -1.0},
    ],
)
def test_invalid_catalog_study_has_no_action(invalid):
    result = _run(dict(_packet(), **invalid))
    assert not result["ok"] and result["strategies"] == {}
    assert result["failure"]["failure_code"] == "MF_STUDY_UNAVAILABLE"


@pytest.mark.parametrize(
    "change",
    [
        {"condition_id": "different"},
        {"provenance": "synthetic_fem"},
        {"provenance": "measured"},
        {"value": float("nan")},
        {"coordinate": True},
    ],
)
def test_observations_must_match_source_and_condition(change):
    packet = _packet()
    packet["observations"][0].update(change)
    assert not _run(packet)["ok"]


def test_inactive_and_noninteger_coordinates_never_reach_botorch():
    packet = _packet(tire=True)
    packet["parameter"] = "spoke_count"
    packet["candidate_values"] = [12, 15.5, 18]
    for row in packet["observations"]:
        row["coordinate"] = 12 if row["coordinate"] == -5 else 18
    assert not _run(packet)["ok"]
    packet["candidate_values"][1] = 15
    result = _run(packet)
    assert result["ok"], result
    assert type(result["strategies"][STRATEGY]["next"]["coordinate"]) is int
    packet["geometry_request"]["parameters"] = {"placement_mode": "cell_size"}
    assert not _run(packet)["ok"]


def test_width_compatibility_and_recorded_sea_dispatch(monkeypatch):
    packet = _packet()
    legacy = {
        "widths_mm": packet["candidate_values"],
        "remaining_budget": 1,
        "condition_id": packet["condition_id"],
        "costs": packet["costs"],
        "observations": [
            {
                "width_mm": row["coordinate"],
                "strength_mpa": row["value"],
                "source": row["source"],
                "condition_id": row["condition_id"],
                "provenance": row["provenance"],
            }
            for row in packet["observations"]
        ],
    }
    decision = _run(legacy)["strategies"][STRATEGY]
    assert decision["recommended_width_mm"] == 1.6
    assert decision["next"]["width_mm"] == 1.4 and "gain_mpa" in decision["next"]
    assert "target_means_mpa" in decision and decision["fem_offset_mpa"] == 2
    sea = choose(
        [1, 2, 3],
        [(0, "utm", 1.0), (2, "utm", 1.5)],
        packet["costs"],
        0.3,
        noise_sd=packet["noise_sd"],
        unit="j_per_g",
    )
    assert "target_means_j_per_g" in sea and "gain_j_per_g" in sea["next"]
    monkeypatch.setattr(
        "experiments.multi_fidelity_strategy.verification_kit_enabled", lambda: False
    )
    assert _run({"schema": SEA_SCHEMA})["failure"]["failure_code"] == "SEA_STUDY_HOLD"
