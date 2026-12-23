"""Contract tests for the dedicated mixed-space LHS visualization."""

from __future__ import annotations

import pytest

from experiments.lhs_design_visualization import (
    build_lhs_design_visualization,
    validate_lhs_design_visualization,
)


def _payload() -> dict[str, object]:
    return build_lhs_design_visualization(
        run_id="run-lhs-contract",
        parameter_space={
            "geometry_type": ["gyroid"],
            "cell_size_mm": [5.0, 6.0, 7.5, 10.0],
            "wall_thickness_mm": [0.20, 0.48],
        },
        trace={
            "step": 3,
            "phase": "initial_design",
            "initial_design": {
                "sampler": "latin_hypercube",
                "target": 8,
                "completed": 2,
                "seed": 7,
                "points": [
                    {"index": 1, "status": "measured", "parameters": {"cell_size_mm": 10.0, "wall_thickness_mm": 0.31}},
                    {"index": 2, "status": "measured", "parameters": {"cell_size_mm": 5.0, "wall_thickness_mm": 0.35}},
                    {"index": 3, "status": "next", "parameters": {"cell_size_mm": 6.0, "wall_thickness_mm": 0.39}},
                    {"index": 4, "status": "planned", "parameters": {"cell_size_mm": 7.5, "wall_thickness_mm": 0.29}},
                ],
            },
        },
    )


def test_build_lhs_design_visualization_exposes_mixed_space_contract() -> None:
    payload = _payload()

    assert payload["schema"] == "lhs_design_visualization.v1"
    assert payload["step"] == 3
    assert payload["design_space"]["x"] == {
        "name": "cell_size_mm",
        "label": "Cell size",
        "unit": "mm",
        "kind": "discrete",
        "values": [5.0, 6.0, 7.5, 10.0],
    }
    assert payload["design_space"]["y"] == {
        "name": "wall_thickness_mm",
        "label": "Wall thickness (mm)",
        "unit": "mm",
        "kind": "continuous",
        "bounds": [0.2, 0.48],
    }
    assert payload["initial_design"]["completed"] == 2
    assert payload["initial_design"]["target"] == 8
    assert payload["initial_design"]["points"][2]["density_stratum"] in range(1, 9)
    assert payload["diagnostics"]["duplicate_count"] == 0
    assert payload["diagnostics"]["coverage_fraction"] == pytest.approx(0.25)
    assert payload["diagnostics"]["centered_discrepancy"] >= 0.0


def test_validate_lhs_design_visualization_rejects_invalid_points() -> None:
    payload = _payload()
    payload["initial_design"]["points"][0]["parameters"]["wall_thickness_mm"] = 0.8

    with pytest.raises(ValueError, match="wall_thickness_mm"):
        validate_lhs_design_visualization(payload)


@pytest.mark.parametrize(
    ("step", "statuses", "expected"),
    [
        (2, ["next", "planned", "planned"], 0),
        (3, ["measured", "next", "planned"], 1),
        (3, ["measured", "measured", "planned"], 2),
        (9, ["measured", "measured", "pending"], 2),
        (9, ["designed", "measured", "measured"], 2),
        (9, ["measured", "measured", "measured"], 3),
    ],
)
def test_lhs_coverage_counts_observed_grid_points_only(step, statuses, expected) -> None:
    """An off-grid seed counts toward BO warm-up but does not fill a sampled coordinate."""
    from copy import deepcopy

    from experiments.lhs_progress import project_design_progress

    trace = {
        "step": step,
        "initial_design": {
            "target": 3,
            "completed": min(3, expected + 1),
            "points": [
                {"status": status, "parameters": {"cell_size_mm": cell, "wall_thickness_mm": wall}}
                for status, cell, wall in zip(statuses, (5.1, 7.2, 9.3), (.65, .85, 1.05), strict=True)
            ],
        },
    }
    original = deepcopy(trace)
    plot = build_lhs_design_visualization(
        run_id="seed-and-grid",
        parameter_space={"cell_size_mm": [5.0, 10.0], "wall_thickness_mm": [.6, 1.2]},
        trace=trace,
    )

    assert trace == original
    assert plot["step"] == step
    assert [point["status"] for point in plot["initial_design"]["points"]] == statuses
    assert plot["initial_design"]["completed"] == expected
    assert plot["diagnostics"]["coverage_fraction"] == pytest.approx(expected / 3)
    assert plot["status"] == ("complete" if expected == 3 else "active")
    assert project_design_progress(plot, {})["initial_design"]["completed"] == expected
