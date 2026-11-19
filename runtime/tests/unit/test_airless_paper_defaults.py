"""The literature-inspired default must reach both layout and actual STL generation."""
import pytest
import trimesh
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, generate_geometry
from workspaces.design.providers.airless_parameters import effective_layout


FAMILIES = ('straight', 'curved', 'sinusoidal', 'honeycomb', 'reentrant',
            'twisted', 'crossed', 'tpms_gyroid', 'tpms_primitive')


@pytest.mark.parametrize('family', FAMILIES)
def test_all_tire_defaults_share_comparison_envelope_and_generate_stl(family, tmp_path):
    catalog = DesignCatalog()
    request = dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                   provider_version='1.0.0')
    normalized = normalize_request(request, catalog)
    assert normalized['specimen_size_mm'] == [142, 142, 28]
    p = normalized['parameters']
    assert p['inner_diameter_mm'] == 82
    assert p['inner_ring'] and p['outer_ring']
    assert p['inner_ring_thickness_mm'] == p['outer_ring_thickness_mm'] == 2
    receipt = generate_geometry(request, tmp_path/'mesh', identity={}, catalog=catalog)
    mesh = trimesh.load_mesh(tmp_path/'mesh/geometry.stl', process=True)
    assert mesh.is_watertight and mesh.body_count == 1
    assert mesh.extents == pytest.approx([142, 142, 28], abs=.1)
    assert receipt['request']['parameters'] == p


@pytest.mark.parametrize('family', ['honeycomb', 'reentrant'])
def test_hexagon_defaults_map_sixteen_repeats_and_fourteen_mm_radial_pitch(family):
    request = normalize_request(dict(module_id='airless_tire_designer',
        geometry_id='airless_'+family, provider_version='1.0.0'), DesignCatalog())
    layout = effective_layout(request)
    assert layout['circumferential_count'] == 16
    assert layout['radial_pitch_mm'] == pytest.approx(14)
    assert request['parameters']['spoke_thickness_mm'] == (2.23 if family == 'honeycomb' else 1.62)


def test_straight_default_uses_paper_count_but_not_column_diameter_for_plate_width():
    import numpy as np
    from workspaces.design.providers import airless
    request = normalize_request(dict(module_id='airless_tire_designer',
        geometry_id='airless_straight', provider_version='1.0.0'), DesignCatalog())
    assert effective_layout(request)['circumferential_count'] == 38
    axis = np.linspace(-71, 71, 513)
    x, y, z = np.meshgrid(axis, axis, [0.], indexing='ij')
    grid = dict(x=x, y=y, z=z, shape=x.shape, spacing_mm=[.001]*3,
                bounds_mm=[[-71,-71,-14],[71,71,14]])
    field = airless.generate_field(grid, request)['field']
    core = (np.hypot(x,y)>43) & (np.hypot(x,y)<69)
    assert np.mean(field[core]<=0) == pytest.approx(.30, abs=.005)


def test_primitive_default_maps_paper_cells_and_generates_a_connected_stl(tmp_path):
    request = dict(module_id='airless_tire_designer', geometry_id='airless_tpms_primitive', provider_version='1.0.0')
    normalized = normalize_request(request, DesignCatalog())
    layout = effective_layout(normalized)
    # Fig. 4: CH=CR=14, AC=22, W=28; bore 82 and radial section 2+26+2 => OD 142.
    assert layout['angular_pitch_deg'] == pytest.approx(360/22)
    assert layout['axial_count'] == 2
    assert layout['radial_pitch_mm'] == 14
    assert normalized['specimen_size_mm'] == [142, 142, 28]
    receipt = generate_geometry(request, tmp_path/'mesh', identity={}, catalog=DesignCatalog())
    mesh = trimesh.load_mesh(tmp_path/'mesh/geometry.stl', process=True)
    assert mesh.is_watertight and mesh.body_count == 1
    assert mesh.extents == pytest.approx([142, 142, 28], abs=.1)
    assert receipt['provider_metadata']['density']['target'] == .30


def test_explicit_saved_primitive_settings_are_not_replaced_by_new_defaults():
    original = dict(outer_diameter_mm=60, inner_diameter_mm=30, width_mm=20,
                    inner_ring_thickness_mm=2.4, outer_ring_thickness_mm=2.4,
                    placement_mode='counts', circumferential_repeats=8, radial_cells=1,
                    axial_cells=1, density_mode='band', iso_half_band=.6)
    request = normalize_request(dict(module_id='airless_tire_designer',
        geometry_id='airless_tpms_primitive', provider_version='1.0.0', parameters=original), DesignCatalog())
    assert all(request['parameters'][key] == value for key,value in original.items())
    assert effective_layout(request)['angular_pitch_deg'] == 45


def test_larger_primitive_grid_does_not_raise_other_provider_or_request_budgets():
    from workspaces.design.meshing import validate_grid_shape
    from workspaces.design.catalog import _geometry_schema
    from copy import deepcopy
    catalog=DesignCatalog()
    with pytest.raises(ValueError, match='resource budget'):
        validate_grid_shape([344,344,69])
    descriptor=deepcopy(catalog.resolve('airless_tire_designer','airless_tpms_primitive','1.0.0')['descriptor'])
    descriptor['sampling_budget_points']=9_000_001
    with pytest.raises(ValueError, match='sampling_budget_points'):
        _geometry_schema(descriptor)
    request=dict(module_id='airless_tire_designer',geometry_id='airless_tpms_primitive',
                 provider_version='1.0.0',sampling_budget_points=50_000_000)
    with pytest.raises(ValueError, match='Unknown geometry request keys'):
        normalize_request(request,catalog)
