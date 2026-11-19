"""A nominal wall is a lower bound after contouring and float32 STL export."""
import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import generate_geometry


def test_user_honeycomb_bends_do_not_drop_below_requested_wall(tmp_path):
    request = dict(module_id='airless_tire_designer', geometry_id='airless_honeycomb',
        provider_version='1.0.0', parameters=dict(outer_diameter_mm=142,
        inner_diameter_mm=82,width_mm=15,inner_ring_thickness_mm=1,
        outer_ring_thickness_mm=1,spoke_thickness_mm=.4,
        circumferential_repeats=16,cell_angle_deg=30,wall_length_ratio=1,
        cell_radial_scale=1.1026577908435842))
    receipt=generate_geometry(request,tmp_path/'mesh',identity={},catalog=DesignCatalog())
    mesh=trimesh.load_mesh(tmp_path/'mesh/geometry.stl',process=True)
    # Independently recorded bend positions from the failing user artifact.
    points=np.array([[59.019551616,-36.700715620],
                     [-53.804661043,6.41824419225],
                     [-42.6936232685,12.766097291]])
    section=mesh.section(plane_origin=[0,0,0],plane_normal=[0,0,1])
    edges=np.concatenate([np.stack([r[:-1,:2],r[1:,:2]],axis=1) for r in section.discrete])
    a,b=edges[:,0],edges[:,1];v=b-a
    for point in points:
        fraction=np.clip(np.sum((point-a)*v,axis=1)/np.sum(v*v,axis=1),0,1)
        clearance=np.linalg.norm(a+fraction[:,None]*v-point,axis=1).min()
        assert 2*clearance >= .4
    assert receipt['request']['parameters']['spoke_thickness_mm'] == .4
    assert mesh.is_watertight and mesh.body_count == 1
    assert np.max(np.linalg.norm(mesh.vertices[:,:2],axis=1)) <= 71.00001
    assert np.min(np.linalg.norm(mesh.vertices[:,:2],axis=1)) >= 40.9999
    proof=receipt['provider_metadata']['planar_wall_floor']
    assert proof['requested_minimum_mm'] == .4
    assert proof['verified_minimum_mm'] >= .4
    assert 0 < proof['spoke_allowance_mm'] < .005
    assert '_planar_wall_constraints' not in receipt['provider_metadata']
    assert 'workspaces/design/planar_wall_guard.py' in receipt['source_files']


@pytest.mark.parametrize('ends,boundary,want', [
    ([[0,0],[2,0]],[[.5,.2],[1.5,.2]],.2),
    ([[0,0],[2,0]],[[1,-1],[1,1]],0),
    ([[0,0],[2,0]],[[3,1],[4,2]],2**.5),
    ([[0,0],[2,0]],[[3,0],[4,0]],1),
])
def test_clearance_checks_entire_segments_not_just_sample_points(ends,boundary,want):
    from workspaces.design.planar_wall_guard import segment_distances
    got=segment_distances(np.asarray(ends,float),np.asarray([boundary],float))
    assert got[0] == pytest.approx(want)


@pytest.mark.parametrize('family,width,rotation,extra,floor',[
    ('honeycomb',.4,23,{},.4),
    ('reentrant',.6,11,{},.6),
    ('curved',.4,37,{},.4),
    ('sinusoidal',.8,0,{},.8),
    ('straight',.4,19,{'wall_radial_gradient':.25},.3),
    ('honeycomb',.8,11,{'tangential_wall_ratio':.5},.4),
])
def test_planar_families_keep_width_floor_after_export(family,width,rotation,extra,floor,tmp_path):
    from workspaces.design.providers.airless import _planar_segments
    from workspaces.design.planar_wall_guard import wall_clearance
    request=dict(module_id='airless_tire_designer',geometry_id='airless_'+family,
        provider_version='1.0.0',orientation_deg=[0,0,rotation],parameters=dict(
        outer_diameter_mm=40,inner_diameter_mm=20,width_mm=5,
        spoke_thickness_mm=width,**extra))
    receipt=generate_geometry(request,tmp_path/'mesh',identity={},catalog=DesignCatalog())
    mesh=trimesh.load_mesh(tmp_path/'mesh/geometry.stl',process=True)
    lines=_planar_segments(family,receipt['request']['parameters'])
    angle=np.deg2rad(rotation)
    rotate=np.array([[np.cos(angle),-np.sin(angle)],[np.sin(angle),np.cos(angle)]])
    assert 2*wall_clearance(mesh,lines@rotate.T,floor/2) >= floor
    assert receipt['provider_metadata']['planar_wall_floor']['requested_minimum_mm'] == pytest.approx(floor)
    assert receipt['request']['parameters']['spoke_thickness_mm'] == width


def test_unsigned_clearance_cannot_certify_a_path_outside_solid():
    from workspaces.design.planar_wall_guard import wall_clearance
    mesh=trimesh.creation.box([2,2,2])
    with pytest.raises(ValueError,match='leaves the solid'):
        wall_clearance(mesh,np.array([[[3.,0.],[4.,0.]]]),.2)


def test_thickness_check_rejects_an_uncorrectable_provider(tmp_path):
    from workspaces.design.planar_meshing import mesh_planar
    # Provider deliberately ignores compensation: never export undersized STL.
    def provider(grid,request):
        return dict(field=np.maximum(np.abs(grid['x'])-.15,np.abs(grid['y'])-1),
            units='mm',design_dimension='2d',bounds_mm=grid['bounds_mm'],
            _planar_wall_constraints=dict(segments=np.array([[[0,-.5],[0,.5]]]),radius_mm=.2))
    request=dict(specimen_size_mm=[4,4,2],orientation_deg=[0,0,0])
    with pytest.raises(ValueError,match='refinement budget'):
        mesh_planar(request,(101,101,2),provider,tmp_path/'bad.stl')
    assert not (tmp_path/'bad.stl').exists()


def test_single_ring_wall_floor_respects_the_prescribed_annular_cut(tmp_path):
    request=dict(module_id='airless_tire_designer',geometry_id='airless_straight',
        provider_version='1.0.0',parameters=dict(outer_diameter_mm=70,
        inner_diameter_mm=30,width_mm=15,inner_ring=False,phase_deg=45,
        spoke_thickness_mm=.4))
    receipt=generate_geometry(request,tmp_path/'mesh',identity={},catalog=DesignCatalog())
    proof=receipt['provider_metadata']['planar_wall_floor']
    assert proof['annular_clip'][:2] == [15,35]
    assert proof['free_end_caps_excluded'] is True
    assert proof['verified_minimum_mm'] >= .4
    assert receipt['checks']['component_count'] == 1


def test_ring_attachment_is_not_excluded_as_a_free_cap(tmp_path):
    from workspaces.design.providers.airless import generate_field,_planar_segments
    from workspaces.design.engine import normalize_request
    from workspaces.design.meshing import create_grid
    request=normalize_request(dict(module_id='airless_tire_designer',geometry_id='airless_straight',
        provider_version='1.0.0',parameters=dict(outer_diameter_mm=40,inner_diameter_mm=20,
        width_mm=5)),DesignCatalog())
    grid=create_grid(request)
    grid['planar_section']=True
    result=generate_field(grid,request)
    constraints=result['_planar_wall_constraints']
    assert constraints['annular_clip'][:2] == [10,20]
    assert constraints['free_end_caps_excluded'] is False
    assert np.array_equal(constraints['segments'],_planar_segments('straight',request['parameters']))
