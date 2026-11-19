"""Ring thickness controls attachment independently of cell-wall thickness."""
import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, generate_geometry
from workspaces.design.providers import airless, airless_tpms
from workspaces.design.providers.airless_parameters import effective_layout, resolved_parameters, attachment_radii


def request(family, **parameters):
    return dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                provider_version='1.0.0', parameters={
                    'outer_diameter_mm':60, 'inner_diameter_mm':30, 'width_mm':12,
                    'inner_ring_thickness_mm':1, 'outer_ring_thickness_mm':1,
                    **parameters})


@pytest.mark.parametrize('family', ['straight','curved','sinusoidal','honeycomb',
                                   'reentrant','twisted','crossed','tpms_primitive','tpms_gyroid'])
@pytest.mark.parametrize('inner,outer', [(1,1), (.6,2.4)])
def test_attachment_uses_each_ring_midpoint_not_wall_radius(family, inner, outer):
    req = normalize_request(request(family, inner_ring_thickness_mm=inner,
                                    outer_ring_thickness_mm=outer), DesignCatalog())
    if family.startswith('tpms_'):
        a,b = attachment_radii(resolved_parameters(req))
        # TPMS cell mapping remains on the free core, separate from overlap.
        _,_,core_a,core_b,_ = airless_tpms._layout(req)
        assert (core_a,core_b) == pytest.approx((15+inner,30-outer))
    else:
        _, _, a, b, _ = airless._radii(resolved_parameters(req))
    assert a == pytest.approx(15 + inner/2)
    assert b == pytest.approx(30 - outer/2)
    layout = effective_layout(req)
    assert layout['inner_overlap_mm'] == pytest.approx(inner/2)
    assert layout['outer_overlap_mm'] == pytest.approx(outer/2)


def test_disabled_ring_does_not_create_overlap_or_move_free_spoke_end():
    req = normalize_request(request('straight', inner_ring=False, spoke_thickness_mm=1.8), DesignCatalog())
    _, _, a, b, _ = airless._radii(req['parameters'])
    assert a == pytest.approx(15.9)
    assert b == pytest.approx(29.5)
    assert effective_layout(req)['inner_overlap_mm'] == 0


def test_physical_tpms_pitch_and_vf_keep_free_core_mapping_separate_from_overlap():
    req = normalize_request(request('tpms_primitive', placement_mode='cylindrical_cells',
        cell_radius_mm=7, cell_height_mm=12, arc_count=8, density_mode='volume_fraction',
        target_volume_fraction=.3, inner_ring_thickness_mm=1, outer_ring_thickness_mm=2), DesignCatalog())
    p = resolved_parameters(req)
    assert p['radial_cells'] == pytest.approx(12/7)
    assert effective_layout(req)['radial_pitch_mm'] == pytest.approx(7)
    rng = np.random.default_rng(547)
    r = np.sqrt(rng.uniform(16**2,28**2,50000))
    theta = rng.uniform(-np.pi,np.pi,50000)
    z = rng.uniform(-6,6,50000)
    grid = dict(x=r*np.cos(theta),y=r*np.sin(theta),z=z,spacing_mm=[.001]*3,
                bounds_mm=[[-30,-30,-6],[30,30,6]])
    out = airless_tpms.generate_field(grid,req)
    assert np.mean(out['field'] < 0) == pytest.approx(.3,abs=.012)
    assert out['density']['basis'] == 'annular_spoke_core_excluding_rings'


@pytest.mark.parametrize('family', ['honeycomb','twisted','tpms_primitive','tpms_gyroid'])
def test_one_mm_ring_stl_is_single_connected_solid_with_bore(family,tmp_path):
    receipt = generate_geometry(request(family),tmp_path/'mesh',identity={},catalog=DesignCatalog())
    mesh = trimesh.load_mesh(tmp_path/'mesh/geometry.stl',process=True)
    assert mesh.is_watertight and mesh.body_count == 1 and mesh.volume > 0
    assert np.min(np.linalg.norm(mesh.vertices[:,:2],axis=1)) >= 14.9
    assert mesh.extents == pytest.approx([60,60,12],abs=.15)
    assert receipt['provider_metadata']['effective_layout']['inner_overlap_mm'] == .5
    assert receipt['provider_metadata']['effective_layout']['outer_overlap_mm'] == .5
    if family == 'twisted':
        # This junction lies exactly on a sample plane. The bounded numerical
        # retry must repair float32 welding without loosening mesh acceptance.
        assert 0 < receipt['provider_metadata']['numerical_field_offset'] <= 2*np.finfo(np.float32).eps*60
