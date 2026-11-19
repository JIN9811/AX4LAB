"""Public controls, migration and real STL checks for annular metamaterials."""
import math
import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.contracts import geometry_input_contract
from workspaces.design.engine import normalize_request, generate_geometry, _load_provider
from workspaces.design.providers.airless import _planar_segments


def request(family, **parameters):
    fixed = dict(outer_diameter_mm=60, inner_diameter_mm=30, width_mm=20,
                 inner_ring_thickness_mm=2.4, outer_ring_thickness_mm=2.4)
    if family in ('honeycomb', 'reentrant'):
        fixed.update(spoke_thickness_mm=1.8, cell_radial_scale=1)
        if 'radial_rows' not in parameters:
            fixed['cell_angle_deg'] = 30 if family=='honeycomb' else -20
    parameters = {**fixed, **parameters}
    if family == 'tpms_primitive':
        parameters={**dict(outer_diameter_mm=60,inner_diameter_mm=30,width_mm=20,
            inner_ring_thickness_mm=2.4,outer_ring_thickness_mm=2.4,
            placement_mode='counts',circumferential_repeats=8,radial_cells=1,axial_cells=1,
            density_mode='band',iso_half_band=.6,radial_phase_deg=0),**parameters}
    return dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                provider_version='1.0.0', parameters=parameters)


@pytest.mark.parametrize('family', ['honeycomb', 'reentrant', 'tpms_primitive', 'tpms_gyroid'])
def test_new_families_expose_disjoint_tire_and_cell_controls(family):
    cat = DesignCatalog()
    rec = cat.geometries.get(('airless_tire_designer', 'airless_'+family))
    assert rec is not None, cat.errors
    contract = geometry_input_contract(cat, rec)
    groups = {s['id']: set(s['fields']) for s in contract['parameter_sections']}
    assert sum(map(len,groups.values())) == len(set.union(*groups.values()))
    assert set.union(*groups.values()) == {f['key'] for f in contract['parameters']}
    assert 'radial_rows' not in groups['tire']
    if family in ('honeycomb', 'reentrant'):
        assert {'cell_angle_deg', 'wall_length_ratio', 'spoke_thickness_mm'} <= groups['unit_cell']
    else:
        assert {'iso_half_band','radial_phase_deg','level_offset'} <= groups['unit_cell']
        assert {'radial_cells','axial_cells'} <= groups['placement']
    assert normalize_request(contract['request_template'], cat) == contract['request_template']


def test_honeycomb_angle_and_ratio_independently_change_centerlines():
    cat = DesignCatalog()
    fields = []
    for changes in ({}, {'cell_angle_deg': 15}, {'wall_length_ratio': 1.5}):
        p = normalize_request(request('honeycomb', **changes), cat)['parameters']
        fields.append(_planar_segments('honeycomb', p))
    for changed in fields[1:]:
        assert changed.shape != fields[0].shape or not np.allclose(changed, fields[0])


def test_legacy_row_count_maps_to_current_ring_midpoint_span():
    req = normalize_request(request('honeycomb', radial_rows=2), DesignCatalog())
    p = req['parameters']
    assert 'radial_rows' not in p
    # Old flat-top cell: horizontal edge C/(3*N), slant dx=edge/2,
    # slant dy=(ring-overlap span)/(2*rows). Reference radius is 22.5 mm.
    h = 2*math.pi*22.5/48
    l = math.hypot(h/2, 3.15)
    assert p['cell_angle_deg'] == pytest.approx(math.degrees(math.atan2(h/2, 3.15)))
    assert p['wall_length_ratio'] == pytest.approx(h/l)
    assert normalize_request(req, DesignCatalog()) == req


@pytest.mark.parametrize('rows', [1, 4])
def test_flat_agent_legacy_rows_use_same_migration_as_nested_input(rows):
    from workspaces.design.agent_inputs import resolve_agent_inputs
    flat = resolve_agent_inputs({'geometry_type':'airless_honeycomb', 'radial_rows':rows})
    nested = resolve_agent_inputs({'geometry_type':'airless_honeycomb',
                                   'geometry_parameters':{'radial_rows':rows}})
    assert flat['geometry_request'] == nested['geometry_request']
    with pytest.raises(ValueError, match='conflicts'):
        resolve_agent_inputs({'geometry_type':'airless_honeycomb', 'radial_rows':rows,
                              'cell_angle_deg':30})


@pytest.mark.parametrize('parameters', [
    {'outer_diameter_mm':60, 'inner_diameter_mm':10, 'width_mm':5,
     'spoke_thickness_mm':1, 'circumferential_repeats':64, 'radial_rows':1},
    {'radial_rows':8},
])
def test_previously_valid_row_fitted_requests_still_generate(tmp_path, parameters):
    rec = generate_geometry(request('honeycomb', **parameters), tmp_path/'legacy',
                            identity={}, catalog=DesignCatalog())
    mesh = trimesh.load_mesh(tmp_path/'legacy'/'geometry.stl', process=True)
    assert mesh.is_watertight and mesh.body_count == 1 and mesh.volume > 0
    assert rec['final_geometry_valid'] and not rec['manufacturing_ready']


@pytest.mark.parametrize('parameters', [
    {'radial_rows': True}, {'radial_rows': 0},
    {'radial_rows': 2, 'cell_angle_deg': 30},
    {'radial_rows': 2, 'wall_length_ratio': 1},
])
def test_legacy_ambiguous_or_invalid_controls_rejected(parameters):
    with pytest.raises(ValueError):
        normalize_request(request('honeycomb', **parameters), DesignCatalog())


def test_reentrant_cell_cannot_fold_through_itself():
    cat = DesignCatalog()
    assert ('airless_tire_designer', 'airless_reentrant') in cat.geometries
    with pytest.raises(ValueError, match='length ratio|intersect|pore'):
        normalize_request(request('reentrant', cell_angle_deg=-45, wall_length_ratio=.8), cat)


@pytest.mark.parametrize('family', ['tpms_primitive', 'tpms_gyroid'])
def test_cylindrical_field_closes_angular_seam_and_changes_with_band(family):
    cat = DesignCatalog()
    assert ('airless_tire_designer', 'airless_'+family) in cat.geometries
    req = normalize_request(request(family), cat)
    provider = _load_provider(cat.resolve(req['module_id'], req['geometry_id'], '1.0.0'))
    x = np.full((2,1,1), -22.5)
    y = np.array([-1e-8, 1e-8]).reshape(2,1,1)
    grid = dict(x=x, y=y, z=np.zeros_like(x), shape=x.shape,
                spacing_mm=[.001]*3, bounds_mm=[[-30,-30,-10],[30,30,10]])
    result = provider(grid, req)
    assert result['field'][0,0,0] == pytest.approx(result['field'][1,0,0], abs=1e-7)
    req['parameters']['iso_half_band'] *= 1.1
    assert not np.allclose(result['field'], provider(grid, req)['field'])


@pytest.mark.parametrize('family', ['honeycomb', 'reentrant', 'tpms_primitive', 'tpms_gyroid'])
def test_real_metamaterial_stl_is_connected_closed_and_preserves_bore(tmp_path, family):
    rec = generate_geometry(request(family), tmp_path/family, identity={}, catalog=DesignCatalog())
    mesh = trimesh.load_mesh(tmp_path/family/'geometry.stl', process=True)
    assert mesh.is_watertight and mesh.body_count == 1 and mesh.volume > 0
    assert np.allclose(mesh.extents, [60,60,20], atol=.6)
    assert np.min(np.linalg.norm(mesh.vertices[:,:2], axis=1)) >= 14.9
    assert rec['final_geometry_valid'] and not rec['manufacturing_ready']
    if family.startswith('tpms_'):
        assert rec['provider_metadata']['thickness_definition'] == 'dimensionless_nodal_half_band'
    else:
        assert rec['provider_metadata']['cell_layout']['radial_pitch_mm'] > 0


def test_dense_tpms_is_rejected_before_grid_allocation():
    cat = DesignCatalog()
    assert ('airless_tire_designer', 'airless_tpms_primitive') in cat.geometries
    with pytest.raises(ValueError, match='grid.*budget'):
        normalize_request(request('tpms_primitive', iso_half_band=.05, radial_cells=4), cat)


def test_old_saved_profile_returns_migrated_draft_without_rewriting_storage(tmp_path):
    from copy import deepcopy
    from workspaces.design.service import DesignService
    service = DesignService(tmp_path/'memory', tmp_path/'artifacts')
    try:
        old = dict(id='legacy', name='Previous honeycomb', revision=3,
                   request=request('honeycomb', radial_rows=2))
        data = deepcopy(service.store.data)
        data['profiles']['legacy'] = old
        service.store.save(data)
        loaded = service.profile('legacy')
        assert loaded['available']
        assert 'radial_rows' not in loaded['request']['parameters']
        assert loaded['request']['parameters']['cell_angle_deg'] != 30
        assert service.store.data['profiles']['legacy'] == old
        saved = service.update_profile('legacy', {'name':old['name'], 'request':loaded['request']}, 3)
        assert saved['revision'] == 4 and 'radial_rows' not in saved['request']['parameters']
    finally:
        service.shutdown()
