"""Actual six-family STL generation, not pictures or nominal dimensions."""
import hashlib
import numpy as np
import pytest
import trimesh
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import generate_geometry, normalize_request, _load_provider
from workspaces.design.meshing import create_grid

FAMILIES = ['straight', 'curved', 'sinusoidal', 'honeycomb', 'twisted', 'crossed']

def request(family, **kw):
    # Keep the original small regression geometry explicit. Current defaults
    # for all nine families are generated in test_airless_paper_defaults.py.
    p = dict(outer_diameter_mm=60, inner_diameter_mm=30, width_mm=20,
             inner_ring_thickness_mm=2.4, outer_ring_thickness_mm=2.4)
    if family == 'straight':
        p.update(spoke_count=16, spoke_thickness_mm=1.8)
    if family == 'honeycomb':
        p.update(spoke_thickness_mm=1.8, cell_radial_scale=1)
    kw['parameters'] = {**p, **kw.get('parameters', {})}
    return dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                provider_version='1.0.0', **kw)

@pytest.mark.parametrize('family', FAMILIES)
def test_small_stl_is_connected_watertight_and_has_bore(tmp_path, family):
    receipt = generate_geometry(request(family), tmp_path/family, identity={}, catalog=DesignCatalog())
    mesh = trimesh.load_mesh(tmp_path/family/'geometry.stl', process=True)
    assert mesh.is_watertight and mesh.volume > 0
    assert mesh.body_count == 1
    assert np.allclose(mesh.extents, [60, 60, 20], atol=.6)
    assert np.min(np.linalg.norm(mesh.vertices[:, :2], axis=1)) >= 14.9
    assert receipt['manufacturing_ready'] is False
    assert receipt['final_geometry_valid'] is True
    if family not in ['twisted', 'crossed']:
        assert receipt['artifacts']['section_svg']['basename'] == 'section.svg'
        svg = (tmp_path/family/'section.svg').read_text()
        assert '<path ' in svg and 'mm' in svg and '<script' not in svg

@pytest.mark.parametrize('family', FAMILIES)
def test_planar_vs_spatial_field(family):
    catalog = DesignCatalog(); req = normalize_request(request(family), catalog)
    field = _load_provider(catalog.resolve(req['module_id'], req['geometry_id'], '1.0.0'))(create_grid(req), req)['field']
    if family in ['twisted', 'crossed']:
        assert not np.allclose(field[:, :, 32], field[:, :, 64])
    else:
        assert np.allclose(field[:, :, 32], field[:, :, 64])

def test_zero_twist_matches_planar_and_repeat_is_deterministic(tmp_path):
    catalog = DesignCatalog()
    req = normalize_request(request('twisted', parameters={'twist_deg': 0}), catalog)
    field = _load_provider(catalog.resolve(req['module_id'], req['geometry_id'], '1.0.0'))(create_grid(req), req)['field']
    assert np.allclose(field[:, :, 32], field[:, :, 64])
    a = generate_geometry(request('straight'), tmp_path/'a', identity={}, catalog=catalog)
    b = generate_geometry(request('straight'), tmp_path/'b', identity={}, catalog=catalog)
    assert a['artifacts'] == b['artifacts']

def test_ringless_disconnected_has_no_published_receipt_or_svg(tmp_path):
    with pytest.raises(ValueError, match='checks|connected'):
        generate_geometry(request('straight', parameters={'inner_ring': False, 'outer_ring': False}), tmp_path/'bad', identity={}, catalog=DesignCatalog())
    assert not (tmp_path/'bad/receipt.json').exists()
    assert not (tmp_path/'bad/section.svg').exists()

def test_changed_size_single_ring_and_phase(tmp_path):
    rec = generate_geometry(request('straight', parameters={'outer_diameter_mm': 70, 'width_mm': 15, 'inner_ring': False, 'phase_deg': 45}), tmp_path/'wide', identity={}, catalog=DesignCatalog())
    assert np.allclose(np.diff(rec['bounds_mm'], axis=0)[0], [70,70,15], atol=.6)
