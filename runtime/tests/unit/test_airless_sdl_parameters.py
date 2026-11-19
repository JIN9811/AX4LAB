"""SDL input independence, effective placement and real geometry evidence."""
from copy import deepcopy
import math
import numpy as np
import pytest
import trimesh
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, generate_geometry, describe_request
from workspaces.design.contracts import geometry_input_contract
from workspaces.design.providers.airless_parameters import resolved_parameters, effective_layout
from workspaces.design.providers import airless, airless_tpms
from workspaces.design.service import DesignService
from workspaces.design.agent_inputs import resolve_agent_inputs


def req(family='tpms_gyroid', **p):
    # Fixed small shape-control fixture; paper-default meshes are tested separately.
    fixed = dict(outer_diameter_mm=60, inner_diameter_mm=30, width_mm=20,
                 inner_ring_thickness_mm=2.4, outer_ring_thickness_mm=2.4)
    if family in ('honeycomb', 'reentrant'):
        fixed.update(spoke_thickness_mm=1.8, cell_radial_scale=1,
                     cell_angle_deg=30 if family=='honeycomb' else -20)
    if family == 'straight':
        fixed.update(spoke_count=16, spoke_thickness_mm=1.8)
    p = {**fixed, **p}
    if family == 'tpms_primitive':
        p={**dict(outer_diameter_mm=60,inner_diameter_mm=30,width_mm=20,
            inner_ring_thickness_mm=2.4,outer_ring_thickness_mm=2.4,
            placement_mode='counts',circumferential_repeats=8,radial_cells=1,axial_cells=1,
            density_mode='band',iso_half_band=.6,radial_phase_deg=0),**p}
    return dict(module_id='airless_tire_designer', geometry_id='airless_'+family,
                provider_version='1.0.0', parameters=p)


def normalized(family='tpms_gyroid', **p):
    return normalize_request(req(family, **p), DesignCatalog())


def test_pitch_resolves_counts_without_rewriting_requested_inputs():
    r = normalized(placement_mode='cell_size', circumferential_cell_size_mm=18,
                   radial_cell_size_mm=10, axial_cell_size_mm=20)
    p = resolved_parameters(r)
    assert p['circumferential_repeats'] == 8
    assert p['radial_cells'] == p['axial_cells'] == 1
    assert r['parameters']['circumferential_cell_size_mm'] == 18
    layout = effective_layout(r)
    assert layout['circumferential_pitch_mm'] == pytest.approx(2*math.pi*22.5/8)
    assert layout['radial_pitch_mm'] == pytest.approx(10.2)
    assert normalize_request(r, DesignCatalog()) == r


def test_active_sdl_keys_and_service_profile_agent_roundtrip(tmp_path):
    service = DesignService(tmp_path/'memory', tmp_path/'artifacts')
    try:
        request = req('honeycomb', placement_mode='cell_size', circumferential_cell_size_mm=9,
                      cell_tilt_deg=8, tangential_wall_ratio=1.2, cell_radial_scale=1.15)
        validated = service.validate(request)
        keys = validated['active_parameter_keys']
        assert 'circumferential_cell_size_mm' in keys and 'circumferential_repeats' not in keys
        profile = service.create_profile({'name':'SDL placement', 'request':request})
        assert service.profile(profile['id'])['request'] == validated['request']
        agent = resolve_agent_inputs({'geometry_request':request})['geometry_request']
        assert agent['parameters'] == validated['request']['parameters']
        assert validated['effective_layout']['circumferential_count'] == 16
    finally:
        service.shutdown()


@pytest.mark.parametrize('family', ['straight','curved','sinusoidal','twisted','crossed',
                                    'honeycomb','reentrant','tpms_primitive','tpms_gyroid'])
def test_contract_has_placement_inputs_and_effective_layout(family):
    c = DesignCatalog()
    contract = geometry_input_contract(c, c.resolve('airless_tire_designer','airless_'+family,'1.0.0'))
    groups = {s['id']: set(s['fields']) for s in contract['parameter_sections']}
    assert {'placement_mode','circumferential_cell_size_mm'} <= groups.get('placement',groups['tire'])
    assert contract['effective_layout']['circumferential_count'] >= 4
    assert 'circumferential_cell_size_mm' not in contract['active_parameter_keys']


@pytest.mark.parametrize('pitch', [.1,1000])
def test_impossible_target_pitch_rejected_not_clamped(pitch):
    with pytest.raises(ValueError):
        normalized(placement_mode='cell_size', circumferential_cell_size_mm=pitch)


def sample_field(r):
    x,y,z = np.meshgrid(np.linspace(-29,29,61),np.linspace(-29,29,61),np.linspace(-9,9,9),indexing='ij')
    grid = dict(x=x,y=y,z=z,world_x=x,world_y=y,world_z=z,shape=x.shape,
                spacing_mm=[.001]*3,bounds_mm=[[-30,-30,-10],[30,30,10]])
    return (airless_tpms if 'tpms' in r['geometry_id'] else airless).generate_field(grid,r)['field']


@pytest.mark.parametrize('key,value', [('cell_tilt_deg',8),('cell_twist_deg',12),
    ('radial_phase_deg',25),('axial_phase_deg',35),('level_offset',.15),
    ('radial_band_gradient',.1),('axial_band_gradient',.1),('radial_cell_bias',.15)])
def test_each_tpms_shape_control_changes_solid(key,value):
    base = normalized()
    changed = normalized(**{key:value})
    assert np.count_nonzero((sample_field(base)<0) != (sample_field(changed)<0)) > 5


@pytest.mark.parametrize('key,value', [('cell_tilt_deg',8),('cell_radial_scale',1.2),
    ('cell_radial_phase',.2),('tangential_wall_ratio',1.3),
    ('wall_radial_gradient',.15),('radial_cell_bias',.2)])
def test_each_hex_shape_control_changes_solid(key,value):
    base = normalized('honeycomb')
    changed = normalized('honeycomb',**{key:value})
    assert np.count_nonzero((sample_field(base)<0) != (sample_field(changed)<0)) > 5


@pytest.mark.parametrize('family,key,value', [('straight','wall_radial_gradient',.2),
    ('curved','bow_asymmetry',.5),('sinusoidal','wave_phase_deg',45),
    ('sinusoidal','wave_amplitude_gradient',.5),('twisted','twist_bias',.5)])
def test_spoke_shape_controls_change_solid(family,key,value):
    assert np.count_nonzero((sample_field(normalized(family))<0) !=
                           (sample_field(normalized(family,**{key:value}))<0))>5


def test_new_neutral_defaults_preserve_old_fields():
    for family in ('honeycomb','tpms_gyroid','curved','sinusoidal','twisted'):
        r = normalized(family)
        old = deepcopy(r)
        for key in ('placement_mode','circumferential_cell_size_mm','radial_cell_size_mm',
                    'axial_cell_size_mm','cell_tilt_deg','cell_twist_deg','radial_phase_deg',
                    'axial_phase_deg','level_offset','radial_band_gradient','axial_band_gradient',
                    'radial_cell_bias','cell_radial_scale','cell_radial_phase','tangential_wall_ratio',
                    'wall_radial_gradient','bow_asymmetry','wave_phase_deg','wave_amplitude_gradient','twist_bias'):
            old['parameters'].pop(key,None)
        assert np.allclose(sample_field(r),sample_field(old))


def test_graded_tpms_seam_and_minimum_band_sampling():
    r = normalized('tpms_primitive',cell_tilt_deg=8,cell_twist_deg=12,radial_phase_deg=30,axial_phase_deg=20,
                   radial_band_gradient=.1,axial_band_gradient=.1,radial_cell_bias=.1)
    x=np.full((2,1,1),-22.5); y=np.array([-1e-9,1e-9]).reshape(2,1,1); z=np.zeros_like(x)
    grid=dict(x=x,y=y,z=z,shape=x.shape,spacing_mm=[.001]*3,bounds_mm=[[-30,-30,-10],[30,30,10]])
    f=airless_tpms.generate_field(grid,r)
    assert f['field'][0,0,0] == pytest.approx(f['field'][1,0,0],abs=1e-7)
    assert f['minimum_band_width_bound_mm'] < airless_tpms.generate_field(grid,normalized('tpms_primitive'))['minimum_band_width_bound_mm']


def test_combined_grading_uses_slabs_but_extreme_sampling_is_rejected():
    from workspaces.design.engine import _sampling_shape
    catalog = DesignCatalog()
    value = normalized(cell_tilt_deg=8,cell_twist_deg=12,radial_band_gradient=.1,
                       axial_band_gradient=.1,radial_cell_bias=.1)
    record = catalog.resolve(value['module_id'],value['geometry_id'],'1.0.0')
    shape = _sampling_shape(record,value)
    assert math.prod(shape) > 4_251_528
    assert value['parameters']['cell_twist_deg'] == 12
    with pytest.raises(ValueError,match='resource budget'):
        normalized(cell_tilt_deg=8,cell_twist_deg=12,radial_band_gradient=.1,
                   axial_band_gradient=.1,radial_cell_bias=.1,iso_half_band=.05,
                   radial_cells=8,axial_cells=8)


def test_stretched_cell_reports_actual_lengths():
    r=normalized('honeycomb',cell_radial_scale=1.2)
    layout=effective_layout(r)
    ref=layout['reference_radius_mm']
    l=2*math.pi*ref/(2*16*(1+math.sin(math.radians(30))))
    assert layout['inclined_wall_length_mm']==pytest.approx(math.hypot(l*.5,l*math.cos(math.radians(30))*1.2))


@pytest.mark.parametrize('family,parent,children',[
    ('curved','bow_mm',['bow_asymmetry']),('twisted','twist_deg',['twist_bias']),
    ('sinusoidal','wave_amplitude_mm',['wave_phase_deg','wave_amplitude_gradient'])])
def test_disabled_shape_excludes_ineffective_sdl_controls(family,parent,children):
    r=normalized(family,**{parent:0})
    assert not set(children)&set(describe_request(r,DesignCatalog())['active_parameter_keys'])


def test_combined_hex_warp_chord_error_is_below_wall_tolerance():
    from workspaces.design.providers.airless_cells import cell_segments
    r=normalized('honeycomb',cell_tilt_deg=45,radial_cell_bias=.5,
                 cell_radial_scale=2,cell_angle_deg=1,circumferential_repeats=4)
    p=r['parameters']; _,_,a,b,_=airless._radii(p); bias=.5
    largest=0
    for start,end in cell_segments(p,a,b):
        radius=np.linalg.norm([start,end],axis=1)
        position=(radius-a)/(b-a)
        s=(1+bias-np.sqrt((1+bias)**2-4*bias*position))/(2*bias)
        angle0=np.arctan2(start[1],start[0])
        da=np.arctan2(start[0]*end[1]-start[1]*end[0],np.dot(start,end))
        t=np.linspace(0,1,101); local=s[0]+t*(s[1]-s[0])
        rr=a+(b-a)*(local+bias*local*(1-local)); angles=angle0+da*t
        exact=np.column_stack((rr*np.cos(angles),rr*np.sin(angles)))
        v=end-start; projection=np.clip((exact-start)@v/np.dot(v,v),0,1)
        largest=max(largest,float(np.linalg.norm(exact-start-projection[:,None]*v,axis=1).max()))
    assert largest <= p['spoke_thickness_mm']/20


def test_crossed_derived_bays_obey_same_bound_as_explicit_count():
    with pytest.raises(ValueError,match='Axial target'):
        normalized('crossed',placement_mode='cell_size',axial_cell_size_mm=2.5)


def test_honeycomb_asymmetric_rings_report_true_reference_pitch():
    r=normalized('honeycomb',inner_ring_thickness_mm=3.4)
    from workspaces.design.providers.airless_cells import cell_layout
    p=r['parameters']; _,_,a,b,_=airless._radii(p)
    assert effective_layout(r)['reference_radius_mm']==cell_layout(p,a,b)['reference_radius_mm']


@pytest.mark.parametrize('family,params', [
    ('honeycomb',dict(cell_tilt_deg=8,cell_radial_scale=1.1,tangential_wall_ratio=1.2,wall_radial_gradient=.1)),
    ('tpms_primitive',dict(cell_tilt_deg=5,radial_phase_deg=20,radial_band_gradient=.1)),
    ('tpms_gyroid',dict(cell_tilt_deg=3,radial_phase_deg=20,level_offset=.1)),
])
def test_expanded_controls_generate_watertight_connected_stl(tmp_path,family,params):
    receipt=generate_geometry(req(family,**params),tmp_path/family,identity={},catalog=DesignCatalog())
    mesh=trimesh.load_mesh(tmp_path/family/'geometry.stl',process=True)
    assert mesh.is_watertight and mesh.body_count==1 and mesh.volume>0
    assert receipt['final_geometry_valid']
    assert receipt['provider_metadata']['effective_layout']['circumferential_count']>=4
    if family=='tpms_gyroid':
        assert 0 < receipt['provider_metadata']['numerical_field_offset'] <= 2*np.finfo(np.float32).eps*60
    else:
        assert receipt['provider_metadata']['numerical_field_offset']==0


def test_nodal_retry_requires_explicit_provider_opt_in(tmp_path):
    from workspaces.design.engine import _sampling_shape
    from workspaces.design.meshing import create_grid,mesh_field,validate_mesh
    c=DesignCatalog();r=normalize_request(req(cell_tilt_deg=3,radial_phase_deg=20,level_offset=.1),c)
    grid=create_grid(r,_sampling_shape(c.resolve(r['module_id'],r['geometry_id'],'1.0.0'),r))
    result=airless_tpms.generate_field(grid,r);result.pop('regularize_nodal_zero_level')
    metadata=mesh_field(grid,result,tmp_path/'original.stl')
    assert metadata['numerical_field_offset']==0
    assert not validate_mesh(tmp_path/'original.stl',r['specimen_size_mm'])['ok']
