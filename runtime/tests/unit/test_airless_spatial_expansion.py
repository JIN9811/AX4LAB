"""Public geometry evidence for annular spatial families and material modes."""
import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, describe_request, generate_geometry, _load_provider

TPMS = ('primitive', 'gyroid', 'diamond', 'iwp', 'neovius', 'fischer_koch_s')
NEW = tuple('tpms_'+name for name in TPMS[2:]) + ('bcc', 'fcc', 'octet')


def request(family, representation=None, **parameters):
    value = dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                 provider_version='1.0.0', parameters=parameters)
    if representation:
        value['representation'] = representation
    return value


@pytest.mark.parametrize('family', NEW)
def test_discovered_spatial_family_has_independent_bounded_surface_preview(family):
    catalog = DesignCatalog()
    assert ('airless_tire_designer', 'airless_'+family) in catalog.geometries, catalog.errors
    normalized = normalize_request(request(family), catalog)
    result = describe_request(normalized, catalog, include_layout=True)
    assert result['unit_cell_mesh']['polys']
    assert 3 < len(result['unit_cell_mesh']['points']) <= 75000
    assert result['unit_cell_mesh']['geometry_validated'] is False


@pytest.mark.parametrize('family', TPMS)
def test_networks_are_complementary_and_periodic_in_free_core(family):
    catalog = DesignCatalog()
    fields = []
    for mode in ('network_positive', 'network_negative'):
        req = normalize_request(request('tpms_'+family, mode, density_mode='level',
            level_offset=.13, placement_mode='counts', circumferential_repeats=8), catalog)
        provider = _load_provider(catalog.resolve(req['module_id'], req['geometry_id'], '1.0.0'))
        theta = np.array([-np.pi+1e-10, np.pi-1e-10, .13, .71]).reshape(4,1,1)
        grid = dict(x=56*np.cos(theta), y=56*np.sin(theta), z=np.full_like(theta, 1.3),
                    shape=theta.shape, spacing_mm=[.001]*3, bounds_mm=[[-71,-71,-14],[71,71,14]])
        field = provider(grid, req)['field']
        assert field[0,0,0] == pytest.approx(field[1,0,0], abs=1e-7)
        fields.append(field)
    assert np.array_equal(fields[0] < 0, fields[1] > 0)


def test_signed_network_reference_meshes_enclose_complementary_occupied_regions():
    catalog = DesignCatalog()
    meshes = []
    # Counts-mode fixture: reference radius 56, free radial span 26, width 28.
    pitch = np.array([2*np.pi*56/8, 26., 28.])
    samples = np.random.default_rng(139).uniform(-.45, .45, (240, 3))
    x, y, z = (2*np.pi*(samples + [0, .5, 0])).T
    values = np.sin(x)*np.cos(y) + np.sin(y)*np.cos(z) + np.sin(z)*np.cos(x)
    # Stay away from the coarse preview's interpolated interface.
    away = np.abs(values-.13) > .15
    occupied = []
    for mode in ('network_positive', 'network_negative'):
        req = normalize_request(request('tpms_gyroid', mode, density_mode='level',
            level_offset=.13, placement_mode='counts', circumferential_repeats=8), catalog)
        preview = describe_request(req, catalog, include_layout=True)['unit_cell_mesh']
        mesh = trimesh.Trimesh(vertices=np.asarray(preview['points']).reshape(-1, 3),
                              faces=np.asarray(preview['polys']).reshape(-1, 4)[:, 1:],
                              process=False)
        meshes.append(mesh)
        occupied.append(mesh.contains(samples[away]*pitch))
    # A shared open isosurface with reversed winding cannot satisfy this.
    assert np.all(occupied[0] != occupied[1])
    assert np.array_equal(occupied[0], values[away] > .13)
    assert np.array_equal(occupied[1], values[away] < .13)
    for mesh in meshes:
        assert mesh.is_watertight
        assert mesh.is_winding_consistent
        assert mesh.volume > 0
        assert np.allclose(mesh.bounds, [-pitch/2, pitch/2], atol=1e-5)
        assert not mesh.contains([[pitch[0], 0, 0]])[0]
        # Real crop-face polygons, not merely differently oriented interfaces.
        triangles = mesh.triangles
        on_crop = np.any(np.all(np.isclose(np.abs(triangles), pitch/2, atol=1e-5),
                                 axis=1), axis=1)
        assert np.count_nonzero(on_crop) > 100
    assert sum(mesh.volume for mesh in meshes) == pytest.approx(np.prod(pitch), rel=.01)


@pytest.mark.parametrize('family', TPMS)
@pytest.mark.parametrize('mode', ('network_positive', 'network_negative'))
def test_signed_network_reference_previews_are_capped_bounded_and_label_material_side(family, mode):
    catalog = DesignCatalog()
    req = normalize_request(request('tpms_'+family, mode, density_mode='level',
                                    level_offset=.13), catalog)
    preview = describe_request(req, catalog, include_layout=True)['unit_cell_mesh']
    label = preview['label'].lower()
    assert mode.removeprefix('network_') in label
    assert 'solid network' in label and 'crop' in label and 'band' not in label
    assert preview['kind'] == 'reference_unit_cell'
    assert preview['geometry_validated'] is False
    points = np.asarray(preview['points']).reshape(-1, 3)
    assert 3 < len(points) <= 25000 and np.isfinite(points).all()
    mesh = trimesh.Trimesh(vertices=points,
        faces=np.asarray(preview['polys']).reshape(-1, 4)[:, 1:], process=False)
    assert mesh.is_watertight
    assert mesh.is_winding_consistent and mesh.volume > 0


@pytest.mark.parametrize('family', ('primitive', 'gyroid'))
def test_physical_wall_reference_label_is_not_a_dimensionless_nodal_band(family):
    catalog = DesignCatalog()
    labels = {}
    for mode, extra in (('wall_thickness', {'wall_thickness_mm': 1.2}), ('band', {})):
        req = normalize_request(request('tpms_'+family, density_mode=mode, **extra), catalog)
        preview = describe_request(req, catalog, include_layout=True)['unit_cell_mesh']
        labels[mode] = preview['label'].lower()
        assert preview['geometry_validated'] is False
        assert len(preview['points']) <= 75000
    assert 'physical wall' in labels['wall_thickness'] and 'mm' in labels['wall_thickness']
    assert 'band' not in labels['wall_thickness']
    assert 'nodal band' in labels['band']


@pytest.mark.parametrize('mode', ('network_positive', 'network_negative'))
def test_network_vf_calibration_controls_actual_occupancy(mode):
    from workspaces.design.providers.airless_density import density, coordinates
    from workspaces.design.providers.tpms import nodal
    catalog = DesignCatalog()
    req = normalize_request(request('tpms_gyroid', mode, density_mode='volume_fraction',
                                    target_volume_fraction=.3), catalog)
    p = req['parameters']
    calibration = density(p, 'gyroid', 43, 69, representation=mode)
    rng = np.random.default_rng(837)
    r = np.sqrt(rng.uniform(43**2, 69**2, 60000))
    value = nodal('gyroid', *coordinates(p, r, rng.uniform(-np.pi,np.pi,len(r)),
                                      rng.uniform(-14,14,len(r)),43,69))
    occupancy = value >= calibration['level'] if mode.endswith('positive') else value <= calibration['level']
    assert np.mean(occupancy) == pytest.approx(.3, abs=.01)


def test_physical_wall_has_independent_normal_ray_width_evidence():
    from workspaces.design.providers import airless_material
    req = normalize_request(request('tpms_gyroid', density_mode='wall_thickness',
                                     wall_thickness_mm=2.0), DesignCatalog())
    evidence = airless_material.wall_calibration(req)
    assert evidence['normal_rays'] >= 32
    assert evidence['max_width_error_mm'] <= .1
    assert evidence['target_wall_thickness_mm'] == 2
    # Independent analytic zero point and mapped normal for unwarped Gyroid:
    # phases (0, pi, 0), r=56; gradient in xyz=(-2pi/26,-8/56,2pi/28).
    from workspaces.design.providers.airless_material import wall_distance
    normal=np.array([-2*np.pi/26,-8/56,2*np.pi/28])
    normal/=np.linalg.norm(normal)
    offsets=np.array([-.99,-1.01,.99,1.01])
    points=np.array([[56],[0],[0]])+normal[:,None]*offsets
    distances=wall_distance('gyroid',req['parameters'],points,43,69)
    assert np.array_equal(distances<1,[True,False,True,False])


def test_wall_mode_rejects_unvalidated_grading_and_thick_target():
    catalog=DesignCatalog()
    for parameters in ({'wall_thickness_mm':8},{'wall_thickness_mm':2,'radial_cell_bias':.3}):
        with pytest.raises(ValueError,match='calibrated|grading'):
            normalize_request(request('tpms_gyroid',density_mode='wall_thickness',**parameters),catalog)


def test_physical_wall_and_solid_network_generate_real_distinct_stl(tmp_path):
    parameters=dict(outer_diameter_mm=60,inner_diameter_mm=30,width_mm=20,
                    inner_ring_thickness_mm=2.4,outer_ring_thickness_mm=2.4)
    volumes=[]
    for mode,density_mode,extra in [('cylindrical_sheet','wall_thickness',{'wall_thickness_mm':1.2}),
                                  ('network_positive','volume_fraction',{'target_volume_fraction':.3})]:
        output=tmp_path/mode
        rec=generate_geometry(request('tpms_gyroid',mode,density_mode=density_mode,**parameters,**extra),
                              output,identity={},catalog=DesignCatalog())
        mesh=trimesh.load_mesh(output/'geometry.stl',process=True)
        assert mesh.is_watertight and mesh.body_count==1 and mesh.volume>0
        assert np.linalg.norm(mesh.vertices[:,:2],axis=1).min()>=14.9
        volumes.append(mesh.volume)
        if density_mode=='wall_thickness':
            assert rec['provider_metadata']['wall_calibration']['max_width_error_mm']<.06
    assert abs(volumes[0]-volumes[1])>100


@pytest.mark.parametrize('family', NEW)
def test_representative_spatial_stl_is_connected_closed_and_preserves_bore(tmp_path, family):
    output = tmp_path/family
    rec = generate_geometry(request(family), output, identity={}, catalog=DesignCatalog())
    mesh = trimesh.load_mesh(output/'geometry.stl', process=True)
    assert mesh.is_watertight and mesh.body_count == 1 and mesh.volume > 0
    assert np.allclose(mesh.extents, [142,142,28], atol=.7)
    assert np.linalg.norm(mesh.vertices[:,:2],axis=1).min() >= 40.9
    assert rec['final_geometry_valid'] and not rec['manufacturing_ready']


@pytest.mark.parametrize('family', ('tpms_gyroid','bcc'))
def test_joint_blend_changes_material_but_preserves_annular_clip(family):
    from workspaces.design.meshing import create_grid
    catalog=DesignCatalog()
    results=[]
    for blend in (0,2):
        req=normalize_request(request(family,joint_blend_mm=blend),catalog)
        provider=_load_provider(catalog.resolve(req['module_id'],req['geometry_id'],'1.0.0'))
        from workspaces.design.engine import _sampling_shape
        shape=_sampling_shape(catalog.resolve(req['module_id'],req['geometry_id'],'1.0.0'),req)
        grid=create_grid(req,shape=shape,max_points=9000000)
        result=provider(grid,req)['field']
        r=np.hypot(grid['x'],grid['y'])
        assert np.all(result[(r<41)|(r>71)]>=0)
        results.append(result)
    assert np.count_nonzero(results[1]<results[0])>0


def test_beam_reference_cell_uses_actual_attachment_pitch_and_shear():
    catalog=DesignCatalog()
    meshes=[]
    for tilt in (0,20):
        req=normalize_request(request('bcc',cell_tilt_deg=tilt),catalog)
        mesh=describe_request(req,catalog,include_layout=True)['unit_cell_mesh']
        meshes.append(mesh)
    points=np.array(meshes[0]['points']).reshape(-1,3)
    connectivity=meshes[0]['lines']
    # BCC edge lines contain one center and one corner; radial ring-midpoint
    # span is 70 - 42 = 28 mm, not the free-core span of 26 mm.
    linepoints=points[[connectivity[i+2] for i in range(0,len(connectivity),3)]]
    assert np.ptp(linepoints[:,1])==pytest.approx(28)
    assert meshes[0]['points']!=meshes[1]['points']


def test_beam_placement_preview_uses_mapped_graph_ring_midpoints():
    catalog=DesignCatalog()
    req=normalize_request(request('bcc'),catalog)
    result=describe_request(req,catalog,include_layout=True)
    points=np.asarray(result['layout_mesh']['points']).reshape(-1,3)
    radii=np.linalg.norm(points[:,:2],axis=1)
    assert radii.min()==pytest.approx(42)
    assert radii.max()==pytest.approx(70)
    assert result['effective_layout']['radial_pitch_mm']==pytest.approx(28)


def test_primitive_negative_network_default_is_connected_without_changing_sheet_default(tmp_path):
    catalog=DesignCatalog()
    sheet=normalize_request(request('tpms_primitive'),catalog)
    assert sheet['parameters']['placement_mode']=='cylindrical_cells'
    assert sheet['parameters']['arc_count']==22
    result=generate_geometry(request('tpms_primitive','network_negative'),tmp_path/'negative',
                             identity={},catalog=catalog)
    mesh=trimesh.load_mesh(tmp_path/'negative'/'geometry.stl',process=True)
    assert result['final_geometry_valid'] and mesh.is_watertight and mesh.body_count==1


@pytest.mark.parametrize('spacing', (2/3,1/3))
def test_spatial_ring_blend_keeps_far_from_beam_pore_empty_at_both_resolutions(spacing):
    from workspaces.design.providers.airless_spatial import generate_field
    req=normalize_request(request('bcc',joint_blend_mm=5),DesignCatalog())
    # At r=43.5, theta=pi/8, z=0 the exact nearest capsule distance is
    # 9.192588 mm, so a 5 mm smooth union cannot alter the +0.5 mm ring field.
    origin=np.array([43.5*np.cos(np.pi/8),43.5*np.sin(np.pi/8),0])
    xyz=np.meshgrid(*(v+np.arange(2)*spacing for v in origin),indexing='ij')
    grid=dict(zip(('x','y','z'),xyz))
    grid.update(zip(('world_x','world_y','world_z'),xyz))
    grid.update(shape=(2,2,2),spacing_mm=[spacing]*3,
                bounds_mm=[origin.tolist(),(origin+spacing).tolist()])
    result=generate_field(grid,req)['field']
    assert result[0,0,0]==pytest.approx(.5,abs=1e-10)


def test_capsule_positive_support_preserves_legacy_truncation_and_extends_exact_distance():
    from workspaces.design.providers.strut import union_distance
    xyz=np.meshgrid([0.,2.,4.,6.],[0.],[0.],indexing='ij')
    grid=dict(zip(('world_x','world_y','world_z'),xyz))
    grid.update(shape=(4,1,1),spacing_mm=[2.]*3,bounds_mm=[[0,0,0],[6,0,0]])
    segments=np.array([[[0.,0.,-1.],[0.,0.,1.]]])
    legacy=union_distance(grid,segments,.5,[0,0,0])
    supported=union_distance(grid,segments,.5,[0,0,0],positive_support_mm=5)
    assert legacy.ravel()==pytest.approx([-.5,1.5,3.5,4.])
    assert supported.ravel()==pytest.approx([-.5,1.5,3.5,5.5])
