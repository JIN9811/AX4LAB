"""Independent volumetric checks on the final implicit tire, before meshing."""
import math

import numpy as np
import pytest

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request
from workspaces.design.providers import airless_tpms


def tire(representation="cylindrical_sheet", **parameters):
    return dict(module_id="airless_tire_designer", geometry_id="airless_tpms_gyroid",
                provider_version="1.0.0", representation=representation,
                parameters=dict(density_mode="volume_fraction", **parameters))


@pytest.mark.parametrize("representation, blend", [
    ("cylindrical_sheet", 0), ("cylindrical_sheet", 5),
    ("network_positive", 5), ("network_negative", 5),
])
def test_vf_applies_to_final_core_including_ring_joins(representation, blend):
    req = normalize_request(tire(representation, joint_blend_mm=blend,
                                 target_volume_fraction=.3), DesignCatalog())

    # One of eight repeats. Uniform r² (not r), different nodes from calibration.
    def mids(n):
        return (np.arange(n) + .5) / n

    r = np.sqrt(43**2 + (69**2 - 43**2)*mids(83))[:, None, None]
    theta = 2*np.pi/8*mids(101)[None, :, None]
    z = 28*(mids(61)[None, None, :] - .5)
    grid = dict(x=r*np.cos(theta), y=r*np.sin(theta), z=z,
                spacing_mm=[.001]*3, bounds_mm=[[-71, -71, -14], [71, 71, 14]])
    out = airless_tpms.generate_field(grid, req)
    final = np.mean(out["field"] < 0)
    assert final == pytest.approx(.30, abs=.004)
    d = out["density"]
    assert d["target"] == .30
    assert d["sampled_achieved"] == d["sampled_final_core"] == pytest.approx(final, abs=.004)

    # Independent Gyroid before any joins, at the actual solved level/band.
    x, y, w = 8*theta, 2*np.pi*(r-43)/26, 2*np.pi*z/28
    f = np.sin(x)*np.cos(y) + np.sin(y)*np.cos(w) + np.sin(w)*np.cos(x)
    if representation == "cylindrical_sheet":
        pre_join = np.mean(np.abs(f) < d["half_band"])
    elif representation == "network_positive":
        pre_join = np.mean(f > d["level"])
    else:
        pre_join = np.mean(f < d["level"])
    assert d["sampled_pre_join_core"] == pytest.approx(pre_join, abs=.004)
    core = math.pi*(69**2 - 43**2)*28
    assert d["core_domain_volume_mm3"] == pytest.approx(core)
    assert d["ring_volume_mm3"] == pytest.approx(math.pi*(43**2 - 41**2 + 71**2 - 69**2)*28)
    assert d["sampled_final_core_volume_mm3"]/core == pytest.approx(final, abs=.004)
    assert d["sampled_junction_added_volume_mm3"]/core == pytest.approx(final-pre_join, abs=.004)
    if blend:
        assert final - pre_join > .04
    else:
        assert d["sampled_junction_added_volume_mm3"] == 0


def test_blend_cannot_force_a_nonpositive_sheet_band():
    with pytest.raises(ValueError, match="unattainable"):
        normalize_request(tire(joint_blend_mm=5, target_volume_fraction=.05), DesignCatalog())


@pytest.mark.parametrize("representation", ["network_positive", "network_negative"])
def test_overlapping_ring_blends_cannot_be_solved_by_a_network_level(representation):
    # In a 2 mm core the ring-only smooth union is solid even at the midpoint.
    req = tire(representation, outer_diameter_mm=94, joint_blend_mm=5, target_volume_fraction=.30)
    with pytest.raises(ValueError, match="unattainable"):
        normalize_request(req, DesignCatalog())


def test_network_twist_refines_axial_sampling_and_rejects_a_coarse_slab():
    req = normalize_request(tire("network_negative", width_mm=4,
                                 circumferential_repeats=8, cell_twist_deg=-90), DesignCatalog())
    # Two extra angular cycles across the width on top of the axial period.
    shape = airless_tpms.sampling_shape(req)
    assert shape[2]-1 >= 24*3
    grid = dict(spacing_mm=[.1, .1, 4/24], bounds_mm=[[-71, -71, -2], [71, 71, 2]],
                x=np.array([56.]), y=np.array([0.]), z=np.array([0.]))
    with pytest.raises(ValueError, match="resolve"):
        airless_tpms.generate_field(grid, req)


def test_extreme_network_twist_exceeds_work_budget_before_allocation():
    req = tire("network_positive", width_mm=4, circumferential_repeats=64, cell_twist_deg=90)
    with pytest.raises(ValueError, match="resource budget"):
        normalize_request(req, DesignCatalog())


@pytest.mark.parametrize("width", [2, 2.4])
def test_crossed_struts_require_positive_axial_pitch(width):
    req = dict(module_id="airless_tire_designer", geometry_id="airless_crossed",
               provider_version="1.0.0", parameters=dict(width_mm=width, strut_diameter_mm=2.4))
    with pytest.raises(ValueError, match="axial pitch"):
        normalize_request(req, DesignCatalog())
