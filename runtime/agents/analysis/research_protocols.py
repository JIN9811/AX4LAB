"""Measurement protocols supported for experimental planning by the Analysis owner."""
from dataclasses import dataclass
from typing import Callable

from experiments.disconnected_lab import sea


@dataclass(frozen=True)
class MeasurementProtocol:
    method: str
    metric: str
    unit: str
    requires: tuple[str, ...]
    parameters: Callable
    owner: str = "analysis_agent"
    metadata_contract: dict | None = None
    preference_terms: tuple[str, ...] = ()


def peak_parameters(_spec):
    return {"method": "peak_force.v1", "branch": "compression", "quantity": "maximum_force_through_half_gauge",
            "strain_interval": [0, 0.5], "geometry_reference": "specimen_gauge_length",
            "coverage": "full_window_required"}


def _window_metric(metric, unit, quantity):
    """Name the loading interval explicitly, including tie handling for peak locations."""
    method = f"{metric}.half_gauge.v1"

    def parameters(spec):
        result = {**peak_parameters(spec), "method": method, "quantity": quantity}
        if "peak" in metric:
            result["ties"] = "first"
        return result

    return MeasurementProtocol(method, metric, unit, ("compression_curve",), parameters)


PROTOCOLS = {
    row.metric: row for row in (
        MeasurementProtocol(sea.METHOD, sea.METRIC, "J/g", ("specimen_mass", "compression_curve"),
                            sea.loading_protocol, metadata_contract={"sea_protocol": {
                                "method": sea.METHOD, "axis": ["x", "y", "z"], "strain_interval": [0, 0.5],
                                "geometry_reference": sea.REFERENCE}}),
        MeasurementProtocol("peak_force.v1", "peak_force_n", "N", ("compression_curve",), peak_parameters,
                            preference_terms=("최대 압축력", "압축 최대 힘")),
    )
}

# Adding a numerical exercise must not implicitly qualify an approved Run or
# change the installed protocol inventory used in an existing review digest.
REHEARSAL_PROTOCOLS = {
    **PROTOCOLS,
    **{row.metric: row for row in (
        _window_metric("displacement_at_peak_mm", "mm", "displacement_at_first_peak"),
        _window_metric("strain_at_peak", "1", "engineering_strain_at_first_peak"),
        _window_metric("energy_absorption_50pct_mj", "mJ", "loading_work_through_half_gauge"),
    )},
}


def authoring_protocols(metric_ids):
    return {metric: {"method": row.method, "unit": row.unit, "requires": list(row.requires),
                     "metadata": row.metadata_contract or {}}
            for metric in metric_ids if (row := PROTOCOLS.get(metric)) is not None}
