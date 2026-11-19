"""Regression for thin airless geometry without dense whole-volume allocation."""
import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import generate_geometry, normalize_request


def tire(family='honeycomb', **parameters):
    return dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                provider_version='1.0.0', parameters=parameters)


def test_user_thin_honeycomb_is_extruded_from_one_section(tmp_path):
    request = tire(outer_diameter_mm=142, inner_diameter_mm=82, width_mm=15,
                   inner_ring_thickness_mm=1, outer_ring_thickness_mm=1,
                   spoke_thickness_mm=.4, circumferential_repeats=16, cell_angle_deg=30,
                   wall_length_ratio=1, cell_radial_scale=1.1026577908435842)
    receipt = generate_geometry(request, tmp_path/'thin', identity={}, catalog=DesignCatalog())
    mesh = trimesh.load_mesh(tmp_path/'thin/geometry.stl', process=True)
    assert mesh.is_watertight and mesh.body_count == 1 and mesh.volume > 0
    assert np.allclose(mesh.extents, [142,142,15], atol=.15)
    assert np.min(np.linalg.norm(mesh.vertices[:,:2], axis=1)) > 40.9
    assert np.allclose(np.unique(mesh.vertices[:,2]), [-7.5,7.5])
    meta = receipt['provider_metadata']
    assert meta['sampling'] == 'single_section_extrusion'
    assert meta['grid_shape'][2] == 1
    assert 'section_svg' in receipt['artifacts']


def test_spatial_request_can_exceed_dense_budget_without_lowering_resolution():
    request = tire('twisted', outer_diameter_mm=142, inner_diameter_mm=82, width_mm=15,
                   inner_ring_thickness_mm=1, outer_ring_thickness_mm=1,
                   spoke_thickness_mm=.6, twist_deg=10)
    normalized = normalize_request(request, DesignCatalog())
    assert normalized['parameters']['spoke_thickness_mm'] == .6


def test_extreme_planar_sampling_still_rejects_before_allocation():
    with pytest.raises(ValueError, match='budget'):
        normalize_request(tire(outer_diameter_mm=300, inner_diameter_mm=82,
                               spoke_thickness_mm=.2), DesignCatalog())


@pytest.mark.parametrize('family', ['twisted','crossed','tpms_primitive','tpms_gyroid'])
def test_chunk_seams_match_dense_geometry(tmp_path, family):
    from workspaces.design.engine import _sampling_shape, _load_provider
    from workspaces.design.meshing import create_grid, mesh_field
    from workspaces.design.chunked_meshing import mesh_chunked
    catalog = DesignCatalog()
    req = tire(family, outer_diameter_mm=36,inner_diameter_mm=18,width_mm=10,
               inner_ring_thickness_mm=2,outer_ring_thickness_mm=2)
    if family.startswith('tpms'):
        req['parameters'].update(placement_mode='counts',circumferential_repeats=6,
                                 radial_cells=1,axial_cells=1,density_mode='volume_fraction',
                                 target_volume_fraction=.6 if family.endswith('gyroid') else .3)
    req['orientation_deg'] = [0,0,17]
    normalized = normalize_request(req,catalog)
    record = catalog.resolve(normalized['module_id'],normalized['geometry_id'],'1.0.0')
    shape = _sampling_shape(record,normalized)
    provider = _load_provider(record)
    grid = create_grid(normalized,shape)
    dense = mesh_field(grid,provider(grid,normalized),tmp_path/'dense.stl')
    chunk = mesh_chunked(normalized,shape,provider,tmp_path/'chunk.stl',slab_planes=11)
    a,b = (trimesh.load_mesh(tmp_path/(name+'.stl'),process=True) for name in ('dense','chunk'))
    assert b.is_watertight and b.body_count == a.body_count and b.is_winding_consistent
    assert np.allclose(a.bounds,b.bounds,atol=1e-6)
    assert b.volume == pytest.approx(a.volume,rel=2e-5)
    assert chunk['sampled_solid_fraction'] == dense['sampled_solid_fraction']
    assert chunk.get('density') == dense.get('density')
    assert chunk['slab_count'] > 1
    assert chunk['peak_slab_points'] <= chunk['working_point_budget']


def test_empty_slabs_and_internal_plane_surface_have_no_extra_caps(tmp_path):
    from workspaces.design.chunked_meshing import mesh_chunked
    def sphere(grid, request):
        return dict(field=grid['x']**2+grid['y']**2+grid['z']**2-4,
                    bounds_mm=grid['bounds_mm'],units='mm',method='test_sphere')
    req = dict(specimen_size_mm=[12,12,12],orientation_deg=[0,0,0])
    meta = mesh_chunked(req,(65,65,65),sphere,tmp_path/'sphere.stl',slab_planes=3)
    mesh = trimesh.load_mesh(tmp_path/'sphere.stl',process=True)
    assert mesh.is_watertight and mesh.body_count == 1
    assert mesh.volume == pytest.approx(4/3*np.pi*2**3,rel=.02)
    assert meta['slab_count'] == 32


def test_chunk_total_and_xy_limits_are_independent():
    from workspaces.design.chunked_meshing import validate_chunked_shape
    with pytest.raises(ValueError,match='unique-lattice resource budget'):
        validate_chunked_shape((1000,1000,1000))
    with pytest.raises(ValueError,match='slab memory budget'):
        validate_chunked_shape((2000,2000,4))


def test_overlap_and_retry_work_is_counted_before_next_provider_call(tmp_path,monkeypatch):
    from workspaces.design import chunked_meshing as cm
    seen = []
    def provider(grid,request):
        seen.append(grid['shape'])
        return dict(field=grid['x']**2+grid['y']**2+grid['z']**2-4,
                    bounds_mm=grid['bounds_mm'],units='mm',method='sphere')
    monkeypatch.setattr(cm,'MAX_EVALUATED_POINTS',4000)
    req = dict(specimen_size_mm=[12,12,12],orientation_deg=[0,0,0])
    with pytest.raises(ValueError,match='evaluated-work'):
        cm.mesh_chunked(req,(16,16,16),provider,tmp_path/'mesh.stl',slab_planes=3)
    assert len(seen) == 3  # 1296 + 972 + 972; next overlapping slab exceeds 4000.


def test_nested_planar_holes_and_islands_preserve_components():
    from workspaces.design.planar_meshing import _extrude_contours
    xy = np.linspace(-6,6,161)
    x,y = np.meshgrid(xy,xy,indexing='ij'); r=np.hypot(x,y)
    field = np.minimum(np.maximum(3-r,r-5),r-1)
    mesh = _extrude_contours(field,np.array([[-6,-6,-1],[6,6,1]]),np.array([.075,.075]),2)
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.body_count == 2
    assert mesh.volume == pytest.approx(2*np.pi*(25-9+1),rel=.002)
