"""The analysis message must name the interval of each published value."""

from types import SimpleNamespace as NS
from copy import deepcopy
import pytest
from app.control.routes import PlanningRoutes
from orchestrator.state import Stage


@pytest.mark.parametrize("reached", [True, False])
def test_chat_distinguishes_peak_and_absorbed_energy_from_full_travel(reached):
    metrics = dict(
        peak_force_N=39.2266,
        peak_force_limit_mm=25,
        peak_force_limit_reached=reached,
        full_curve_peak_force_N=3685.33907,
        energy_absorption_limit_mm=25,
        energy_absorption_limit_reached=reached,
        specific_energy_absorption_J_per_g=0.00033451,
        energy_absorption_50pct_mJ=10.473502,
        energy_absorption_mJ=4841.425425,
    )
    data = dict(
        analysis=dict(
            utm_metrics=metrics, quality_gate=dict(ok_for_bo=reached, checks=dict(private=True))
        ),
        bo_observation=dict(
            metric_name="energy_density_50pct_MJ_per_m3",
            unit="MJ/m3",
            objective_score=0.000083788 if reached else None,
        ),
    )
    before = deepcopy(data)
    text = PlanningRoutes._format_planning_stage_message(
        NS(_runtime_value=str), Stage.ANALYSIS, data, ""
    )
    assert "전체" in text and "3,685.34 N" in text and "4,841.43 mJ" in text
    assert "0–25 mm" in text and "private" not in text and data == before
    if reached:
        assert "39.23 N" in text and "10.47 mJ" in text and "0.00033451 J/g" in text
        assert "보정" in text and "미도달" not in text
    else:
        assert "미도달" in text
        assert all(x not in text for x in ("0.00033451", "39.23", "10.47"))
