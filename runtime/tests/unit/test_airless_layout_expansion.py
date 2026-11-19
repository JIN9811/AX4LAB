"""Independent public and geometric checks for planar cells and two-zone assembly."""
import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, describe_request, generate_geometry, _load_provider


def request(family, **parameters):
    return dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                provider_version='1.0.0', parameters=parameters)


def field(family, coordinates, **parameters):
    catalog = DesignCatalog()
    req = normalize_request(request(family, **parameters), catalog)
    xyz = np.asarray(coordinates, float).reshape(-1, 3)
    grid = {key: xyz[:, i].reshape(-1, 1, 1) for i, key in enumerate(('x', 'y', 'z'))}
    grid.update(shape=(len(xyz), 1, 1), spacing_mm=[.001]*3,
                bounds_mm=[[-71,-71,-14],[71,71,14]])
    return _load_provider(catalog.resolve(req['module_id'], req['geometry_id'], '1.0.0'))(grid, req)['field'].ravel()


@pytest.mark.parametrize('family', ('rhombus', 'antitetrachiral', 'layered'))
def test_new_families_have_bounded_surface_and_placement_previews(family):
    catalog = DesignCatalog()
    assert ('airless_tire_designer', 'airless_'+family) in catalog.geometries, catalog.errors
    req = normalize_request(request(family), catalog)
    result = describe_request(req, catalog, include_layout=True)
    assert result['unit_cell_mesh']['polys']
    assert 3 < len(result['unit_cell_mesh']['points']) <= 75000
    assert result['unit_cell_mesh']['geometry_validated'] is False
    assert result['layout_mesh']['lines']


@pytest.mark.parametrize('family,change', [('rhombus', {'rhombus_angle_deg':60}),
    ('rhombus', {'cell_radial_scale':1.3}), ('antitetrachiral', {'node_radius_mm':4}),
    ('antitetrachiral', {'ligament_width_mm':1.2}), ('antitetrachiral', {'node_wall_width_mm':1.2})])
def test_cell_controls_change_real_material(family, change):
    theta, radius = np.meshgrid(np.linspace(-np.pi,np.pi,93),np.linspace(44,68,29))
    xyz=np.column_stack((radius.ravel()*np.cos(theta.ravel()), radius.ravel()*np.sin(theta.ravel()),np.zeros(theta.size)))
    assert np.count_nonzero((field(family,xyz)<0)!=(field(family,xyz,**change)<0))>10


@pytest.mark.parametrize('family', ('rhombus', 'antitetrachiral'))
def test_periodic_cell_seam_closes(family):
    r=np.linspace(43,69,61)
    values=[]
    for theta in (-np.pi+1e-10,np.pi-1e-10):
        values.append(field(family,np.column_stack((r*np.cos(theta),r*np.sin(theta),np.zeros(len(r))))))
    assert np.allclose(*values,atol=1e-7)


@pytest.mark.parametrize('mode', ('radial','axial'))
def test_layered_has_two_local_zones_and_a_real_joining_band(mode):
    # An entire join plane/annulus must be solid, including points between walls.
    theta=np.linspace(0,2*np.pi,51)
    radius=np.full(51,56.) if mode=='radial' else np.linspace(44,68,51)
    xyz=np.column_stack((radius*np.cos(theta),radius*np.sin(theta),np.zeros(51)))
    assert np.all(field('layered',xyz,assembly_mode=mode,joining_band_mm=2)<0)
    probes=np.column_stack((radius*np.cos(theta),radius*np.sin(theta),np.full(51,5.)))
    if mode=='radial': probes[:,:2]*=64/56
    first=field('layered',probes,assembly_mode=mode,zone_b_family='rhombus')
    second=field('layered',probes,assembly_mode=mode,zone_b_family='reentrant',zone_b_phase_deg=12)
    assert np.count_nonzero((first<0)!=(second<0))>2


@pytest.mark.parametrize('family,parameters', [('antitetrachiral',{'node_radius_mm':12}),
    ('rhombus',{'spoke_thickness_mm':20}), ('layered',{'joining_band_mm':20,'split_fraction':.1})])
def test_overdense_or_zone_consuming_inputs_are_rejected(family,parameters):
    with pytest.raises(ValueError,match='pore|node|band|zone'):
        normalize_request(request(family,**parameters),DesignCatalog())


@pytest.mark.parametrize('family,extra', [('rhombus',{}),('antitetrachiral',{}),
    ('layered',{'assembly_mode':'radial'}),('layered',{'assembly_mode':'axial'})])
def test_representative_export_is_connected_closed_and_preserves_envelope(tmp_path,family,extra):
    output=tmp_path/(family+extra.get('assembly_mode',''))
    parameters=dict(outer_diameter_mm=70,inner_diameter_mm=30,width_mm=8,circumferential_repeats=8)
    rec=generate_geometry(request(family,**parameters,**extra),output,identity={},catalog=DesignCatalog())
    mesh=trimesh.load_mesh(output/'geometry.stl',process=True)
    assert mesh.is_watertight and mesh.body_count==1 and mesh.volume>0
    assert np.linalg.norm(mesh.vertices[:,:2],axis=1).min()>=14.95
    assert np.linalg.norm(mesh.vertices[:,:2],axis=1).max()<=35.01
    assert rec['final_geometry_valid'] and not rec['manufacturing_ready']
    if family!='layered':
        assert rec['provider_metadata']['planar_wall_floor']['verified_minimum_mm']>0


def test_planar_ring_blend_adds_only_local_material_and_preserves_clip():
    theta,r=np.meshgrid(np.linspace(0,2*np.pi,101),np.linspace(40,72,45))
    xyz=np.column_stack((r.ravel()*np.cos(theta.ravel()),r.ravel()*np.sin(theta.ravel()),np.zeros(r.size)))
    base=field('rhombus',xyz,joint_blend_mm=0)
    blended=field('rhombus',xyz,joint_blend_mm=2)
    assert np.count_nonzero(blended<base)>0
    assert np.all(blended[(r.ravel()<41)|(r.ravel()>71)]>=0)


@pytest.mark.parametrize('family', ('straight','curved','sinusoidal','honeycomb','reentrant','twisted','crossed'))
def test_existing_families_accept_zero_and_nonzero_ring_blend(family):
    catalog=DesignCatalog()
    for width in (0,2):
        req=normalize_request(request(family,joint_blend_mm=width),catalog)
        assert req['parameters']['joint_blend_mm']==width


@pytest.mark.parametrize('family', ('rhombus','antitetrachiral','layered'))
def test_large_thin_new_layout_rejected_before_allocating_geometry(family):
    parameters=dict(outer_diameter_mm=500,inner_diameter_mm=400,width_mm=80,
                    circumferential_repeats=8)
    if family=='rhombus': parameters['spoke_thickness_mm']=.2
    elif family=='antitetrachiral': parameters.update(node_wall_width_mm=.2,ligament_width_mm=.2)
    else: parameters.update(zone_a_wall_mm=.2,zone_b_wall_mm=.2)
    with pytest.raises(ValueError,match='budget'):
        normalize_request(request(family,**parameters),DesignCatalog())


@pytest.mark.parametrize('mode', ('radial','axial'))
def test_changing_zone_b_does_not_replace_zone_a(mode):
    theta=np.linspace(0,2*np.pi,81)
    r=np.full(81,47.)
    xyz=np.column_stack((r*np.cos(theta),r*np.sin(theta),np.full(81,-8.)))
    first=field('layered',xyz,assembly_mode=mode,zone_b_family='rhombus')
    second=field('layered',xyz,assembly_mode=mode,zone_b_family='reentrant',zone_b_phase_deg=23,zone_b_wall_mm=.8)
    assert np.array_equal(first<0,second<0)


def test_rhombus_reference_geometry_has_requested_angle_before_stretch():
    from workspaces.design.providers.airless_planar_cells import reference_segments
    p=normalize_request(request('rhombus',rhombus_angle_deg=60,cell_radial_scale=1),DesignCatalog())['parameters']
    edges=reference_segments('rhombus',p,42,70)
    left,apex=edges[0][:2]; right=edges[1][1]
    u,v=left-apex,right-apex
    assert np.dot(u,v)/(np.linalg.norm(u)*np.linalg.norm(v))==pytest.approx(.5)


def test_antitetrachiral_ligaments_are_tangent_with_alternating_node_handedness():
    from workspaces.design.providers.airless_planar_cells import reference_segments
    from workspaces.design.providers.airless_parameters import resolved_parameters
    p=resolved_parameters(normalize_request(request('antitetrachiral',ligament_width_mm=1),DesignCatalog()))
    edges=reference_segments('antitetrachiral',p,42,70)
    ligaments=[(a,b) for a,b,w in edges if w==1]
    # First horizontal ligament touches the node at y=+3; the next row at
    # y=14-3. Radius and ligament direction are perpendicular in both cases.
    for (start,end),center,sign in ((ligaments[0],np.array([0,0]),1),
                                   (ligaments[2],np.array([0,14]),-1)):
        radial=start-center
        assert np.linalg.norm(radial)==pytest.approx(3)
        assert np.dot(radial,end-start)==pytest.approx(0)
        assert radial[1]==pytest.approx(sign*3)


def test_axial_assembly_reference_cells_show_actual_layer_depth():
    catalog=DesignCatalog()
    req=normalize_request(request('layered',assembly_mode='axial',split_fraction=.5),catalog)
    preview=describe_request(req,catalog,include_layout=True)['unit_cell_mesh']
    points=np.asarray(preview['points']).reshape(-1,3)
    assert points[:,2].min()==pytest.approx(-7)
    assert points[:,2].max()==pytest.approx(7)


@pytest.mark.parametrize('family', ('rhombus','antitetrachiral','layered'))
def test_default_gui_parameters_export_valid_stl(tmp_path,family):
    output=tmp_path/family
    rec=generate_geometry(request(family),output,identity={},catalog=DesignCatalog())
    mesh=trimesh.load_mesh(output/'geometry.stl',process=True)
    assert mesh.is_watertight and mesh.body_count==1 and mesh.volume>0
    assert np.linalg.norm(mesh.vertices[:,:2],axis=1).min()>=40.95
    assert np.linalg.norm(mesh.vertices[:,:2],axis=1).max()<=71.01
    assert np.allclose(mesh.extents,[142,142,28],atol=.05)
    assert rec['final_geometry_valid'] and not rec['manufacturing_ready']


@pytest.mark.parametrize('node_radius,wall,pitch', [(.5,.49,2),(1,.2,3)])
def test_antitetrachiral_rejects_rolled_node_closure_or_overlap(node_radius,wall,pitch):
    # Unwrapped checks admit both cases. The first reported node center at
    # r=8 mm has field -0.045418 mm before the rolled-space guard.
    parameters=dict(outer_diameter_mm=70,inner_diameter_mm=10,width_mm=8,
        node_radius_mm=node_radius,node_wall_width_mm=wall,ligament_width_mm=wall,
        radial_pitch_mm=pitch,circumferential_repeats=8)
    with pytest.raises(ValueError,match='[Rr]olled.*node'):
        normalize_request(request('antitetrachiral',**parameters),DesignCatalog())


def test_antitetrachiral_admitted_compressed_node_remains_hollow_without_width_changes():
    parameters=dict(outer_diameter_mm=70,inner_diameter_mm=20,width_mm=8,
        node_radius_mm=.5,node_wall_width_mm=.2,ligament_width_mm=.2,
        radial_pitch_mm=2,circumferential_repeats=8)
    req=normalize_request(request('antitetrachiral',**parameters),DesignCatalog())
    assert req['parameters']['node_wall_width_mm']==.2
    assert req['parameters']['ligament_width_mm']==.2
    # First complete circle center: inner ring midpoint 11 + one 2 mm row.
    assert field('antitetrachiral',[[13,0,0]],**parameters)[0]>0
