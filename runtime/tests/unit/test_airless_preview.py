"""Bounded reference-cell previews are separate from annular tire placement."""
from copy import deepcopy

import numpy as np
import pytest

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import describe_request, normalize_request
from workspaces.design.service import DesignService


FAMILIES = (
    "airless_straight",
    "airless_curved",
    "airless_sinusoidal",
    "airless_twisted",
    "airless_crossed",
    "airless_honeycomb",
    "airless_reentrant",
    "airless_tpms_primitive",
    "airless_tpms_gyroid",
)


def _request(family, **parameters):
    return {
        "module_id": "airless_tire_designer",
        "geometry_id": family,
        "provider_version": "1.0.0",
        "parameters": parameters,
    }


def _connectivity_indices(connectivity):
    indices = []
    cursor = 0
    while cursor < len(connectivity):
        count = connectivity[cursor]
        assert type(count) is int and count >= 2
        indices.extend(connectivity[cursor + 1:cursor + 1 + count])
        cursor += count + 1
    assert cursor == len(connectivity)
    return indices


@pytest.mark.parametrize("family", FAMILIES)
def test_each_airless_family_returns_a_bounded_reference_cell_without_artifacts(tmp_path, family):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        result = service.layout(_request(family))
        mesh = result["unit_cell_mesh"]
        assert mesh["kind"] == "reference_unit_cell"
        assert "reference" in mesh["label"].lower()
        assert "unwrapped" in mesh["label"].lower()
        assert mesh["units"] == "mm"
        assert mesh["geometry_validated"] is False

        points = np.asarray(mesh["points"], dtype=float).reshape(-1, 3)
        assert 1 < len(points) <= 25_000
        assert np.isfinite(points).all()
        assert np.ptp(points, axis=0).max() > 0
        assert np.abs(points).max() < 500

        connectivity = mesh.get("polys", []) + mesh.get("lines", [])
        indices = _connectivity_indices(connectivity)
        assert indices and min(indices) >= 0 and max(indices) < len(points)
        assert result["layout_mesh"]["kind"] in {"envelope_only", "placement_only"}
        assert result["geometry_validated"] is False
        assert service.jobs() == []
        assert not (tmp_path / "artifacts").exists()
    finally:
        service.shutdown()


@pytest.mark.parametrize(
    ("family", "change"),
    (
        ("airless_straight", {"outer_diameter_mm": 155}),
        ("airless_curved", {"bow_mm": 7}),
        ("airless_sinusoidal", {"wave_amplitude_mm": 4}),
        ("airless_twisted", {"twist_deg": 55}),
        ("airless_crossed", {"connection_offset": 2}),
        ("airless_honeycomb", {"cell_angle_deg": 45}),
        ("airless_reentrant", {"cell_angle_deg": -45}),
        ("airless_tpms_primitive", {"level_offset": 0.35}),
        ("airless_tpms_gyroid", {"iso_half_band": 0.4}),
    ),
)
def test_reference_cell_responds_to_family_shape_parameters(tmp_path, family, change):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        before = service.layout(_request(family))["unit_cell_mesh"]["points"]
        after = service.layout(_request(family, **change))["unit_cell_mesh"]["points"]
        assert before != after
    finally:
        service.shutdown()


@pytest.mark.parametrize(
    ("family", "thickness_key"),
    (
        ("airless_straight", "spoke_thickness_mm"),
        ("airless_curved", "spoke_thickness_mm"),
        ("airless_sinusoidal", "spoke_thickness_mm"),
        ("airless_twisted", "spoke_thickness_mm"),
        ("airless_crossed", "strut_diameter_mm"),
        ("airless_honeycomb", "spoke_thickness_mm"),
        ("airless_reentrant", "spoke_thickness_mm"),
    ),
)
def test_wall_and_strut_previews_have_surfaces_that_respond_to_thickness(
        tmp_path, family, thickness_key):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        thin = service.layout(_request(family, **{thickness_key: 1.0}))["unit_cell_mesh"]
        thick = service.layout(_request(family, **{thickness_key: 2.0}))["unit_cell_mesh"]
        assert thin["polys"] and thick["polys"]
        assert thin["points"] != thick["points"]
    finally:
        service.shutdown()


@pytest.mark.parametrize("family", ("airless_honeycomb", "airless_reentrant"))
def test_hexagonal_reference_centerline_has_all_six_distinct_corners(tmp_path, family):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        mesh = service.layout(_request(family))["unit_cell_mesh"]
        count = mesh["lines"][0]
        indices = mesh["lines"][1:count+1]
        points = np.asarray(mesh["points"]).reshape(-1, 3)[indices]
        assert count == 7
        assert len(np.unique(np.round(points[:-1], 9), axis=0)) == 6
        assert points[0] == pytest.approx(points[-1])
    finally:
        service.shutdown()


@pytest.mark.parametrize("family", ("airless_honeycomb", "airless_reentrant"))
def test_tangential_wall_ratio_changes_only_the_cell_wall_surface(tmp_path, family):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        full = service.layout(_request(family, tangential_wall_ratio=1.0))["unit_cell_mesh"]
        narrow = service.layout(_request(family, tangential_wall_ratio=0.5))["unit_cell_mesh"]
        assert full["polys"] == narrow["polys"]
        assert full["lines"] == narrow["lines"]
        assert full["points"] != narrow["points"]
    finally:
        service.shutdown()


def test_uniform_wall_note_is_only_shown_when_tire_wide_grading_is_nonzero(tmp_path):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        plain = service.layout(_request("airless_curved"))["unit_cell_mesh"]
        graded = service.layout(_request("airless_curved", wall_radial_gradient=0.4))["unit_cell_mesh"]
        note = "Reference cell · uniform walls; tire-wide grading in final STL"
        assert note not in plain["label"]
        assert note in graded["label"]
    finally:
        service.shutdown()


def test_unit_preview_failure_keeps_the_tire_layout(monkeypatch, tmp_path):
    from workspaces.design.providers import airless_preview

    def fail(_request):
        raise ValueError("preview budget exhausted")

    monkeypatch.setattr(airless_preview, "unit_cell_mesh", fail)
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts")
    try:
        result = service.layout(_request("airless_straight"))
        assert "unit_cell_mesh" not in result
        assert result["unit_cell_error"] == "preview budget exhausted"
        assert result["layout_mesh"]["kind"] == "envelope_only"
    finally:
        service.shutdown()


def test_non_airless_descriptions_do_not_gain_unit_preview_fields():
    catalog = DesignCatalog()
    request = normalize_request({
        "module_id": "metamaterial_unit_cell_designer",
        "geometry_id": "simple_cubic",
        "provider_version": "1.0.0",
    }, catalog)
    result = describe_request(deepcopy(request), catalog)
    assert "unit_cell_mesh" not in result
    assert "unit_cell_error" not in result
