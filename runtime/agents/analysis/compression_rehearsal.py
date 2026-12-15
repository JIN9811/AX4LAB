"""Numerical checks, not physical evidence or an Objective observation."""
from agents.analysis.loading_curve import curve_through_displacement
from agents.analysis.research_protocols import REHEARSAL_PROTOCOLS
from experiments.disconnected_lab import sea
from objectives.metric_registry import MetricRegistry


def measure(recipe, points):
    limit = recipe.height_mm / 2
    # Checks zero reference, monotone loading, nonnegative force, finite values and
    # full interval before the interpolation helper gets a chance to sort rows.
    joules = sea.loading_work(points, limit)
    clipped, covered = curve_through_displacement(points, limit, endpoint_tolerance_mm=0)
    if not covered:
        raise ValueError("Incomplete loading interval")
    peak = max(clipped, key=lambda row: row["force_N"])
    values = {
        "peak_force_n": peak["force_N"],
        "displacement_at_peak_mm": peak["displacement_mm"],
        "strain_at_peak": peak["displacement_mm"] / recipe.height_mm,
        "energy_absorption_50pct_mj": joules * 1000,
    }
    if recipe.mass_g is not None:
        values[sea.METRIC] = joules / recipe.mass_g
    method = REHEARSAL_PROTOCOLS[recipe.metric]
    if method.method != recipe.method or method.unit != recipe.unit or recipe.metric not in values:
        raise ValueError("Unsupported or incomplete compression protocol")
    value = MetricRegistry.default().validate_metric_value(recipe.metric, values[recipe.metric])
    return dict(value=value, metric=recipe.metric, unit=recipe.unit)
