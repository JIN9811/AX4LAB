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


def authoring_protocols(metric_ids):
    return {metric: {"method": row.method, "unit": row.unit, "requires": list(row.requires),
                     "metadata": row.metadata_contract or {}}
            for metric in metric_ids if (row := PROTOCOLS.get(metric)) is not None}
