"""Physical cell mapping, independent density measurement and read-only layout."""
import math
import numpy as np
import pytest
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, describe_request, generate_geometry
from workspaces.design.providers.airless_parameters import resolved_parameters, effective_layout
from workspaces.design.providers import airless_tpms


def request(**parameters):
    # Fixed small fixture; the new literature default has its own generation test.
    parameters={**dict(outer_diameter_mm=60,inner_diameter_mm=30,width_mm=20,
        inner_ring_thickness_mm=2.4,outer_ring_thickness_mm=2.4,
        placement_mode='counts',circumferential_repeats=8,radial_cells=1,axial_cells=1,
        density_mode='band',iso_half_band=.6,radial_phase_deg=0),**parameters}
    return dict(module_id='airless_tire_designer', geometry_id='airless_tpms_primitive',
                provider_version='1.0.0', parameters=parameters)


def test_physical_cell_pitch_is_not_rounded_to_integer_periods():
    r=normalize_request(request(placement_mode='cylindrical_cells',cell_height_mm=14,
        cell_radius_mm=7,arc_count=8),DesignCatalog())
    p=resolved_parameters(r)
    assert p['axial_cells']==pytest.approx(20/14)
    assert p['radial_cells']==pytest.approx(10.2/7)
    assert p['circumferential_repeats']==8
    layout=effective_layout(r)
    assert layout['radial_pitch_mm']==7
    assert layout['axial_pitch_mm']==14
    assert layout['angular_pitch_deg']==45
    assert normalize_request(r,DesignCatalog())==r
    active=describe_request(r,DesignCatalog())['active_parameter_keys']
    assert {'cell_height_mm','cell_radius_mm','arc_count'} <= set(active)
    assert 'radial_cells' not in active


@pytest.mark.parametrize('vf',[.2,.4])
def test_target_vf_matches_independent_uniform_volume_samples(vf):
    r=normalize_request(request(density_mode='volume_fraction',target_volume_fraction=vf),DesignCatalog())
    # Uniform area in the free annulus; random positions independent of solver quadrature.
    rng=np.random.default_rng(547)
    rad=np.sqrt(rng.uniform(17.4**2,27.6**2,50000));theta=rng.uniform(-math.pi,math.pi,50000)
    z=rng.uniform(-10,10,50000)
    grid=dict(x=rad*np.cos(theta),y=rad*np.sin(theta),z=z,
              spacing_mm=[.001]*3,bounds_mm=[[-30,-30,-10],[30,30,10]])
    out=airless_tpms.generate_field(grid,r)
    assert np.mean(out['field']<0)==pytest.approx(vf,abs=.012)
    assert out['density']['basis']=='annular_spoke_core_excluding_rings'
    assert out['density']['target']==vf


def test_live_layout_uses_same_placement_but_does_not_create_jobs(tmp_path):
    from workspaces.design.service import DesignService
    service=DesignService(tmp_path/'memory',tmp_path/'artifacts')
    try:
        result=service.layout(request(placement_mode='cylindrical_cells',cell_height_mm=14,
            cell_radius_mm=7,arc_count=8,phase_deg=45))
        mesh=result['layout_mesh']
        assert mesh['kind']=='placement_only'
        points=np.array(mesh['points']).reshape(-1,3)
        assert points.max(axis=0)==pytest.approx([30,30,10])
        assert points.min(axis=0)==pytest.approx([-30,-30,-10])
        assert len(mesh['lines'])>0
        assert result['effective_layout']['axial_pitch_mm']==14
        assert service.jobs()==[] and not (tmp_path/'artifacts').exists()
        assert len(points)<50000
    finally: service.shutdown()


def test_non_tpms_layout_does_not_claim_cell_mapping(tmp_path):
    from workspaces.design.service import DesignService
    service=DesignService(tmp_path/'memory',tmp_path/'artifacts')
    try:
        req={**request(), 'geometry_id':'airless_twisted', 'parameters':{}}
        assert service.layout(req)['layout_mesh']['kind']=='envelope_only'
    finally: service.shutdown()


def test_layout_and_final_share_pitch_and_density_through_profile_and_agent(tmp_path):
    from workspaces.design.service import DesignService
    from workspaces.design.agent_inputs import resolve_agent_inputs
    service=DesignService(tmp_path/'memory',tmp_path/'artifacts')
    try:
        req=request(placement_mode='cylindrical_cells',cell_height_mm=20,cell_radius_mm=12,
                    arc_count=8,density_mode='volume_fraction',target_volume_fraction=.4)
        layout=service.layout(req)
        profile=service.create_profile({'name':'CH CR AC VF','request':req})
        agent=resolve_agent_inputs({'geometry_request':req})['geometry_request']
        assert agent==profile['request']==layout['request']
    finally: service.shutdown()


def test_physical_cells_and_target_vf_generate_connected_watertight_stl(tmp_path):
    import trimesh
    req=request(placement_mode='cylindrical_cells',cell_height_mm=20,cell_radius_mm=14,
                arc_count=8,density_mode='volume_fraction',target_volume_fraction=.3)
    receipt=generate_geometry(req,tmp_path/'result',identity={},catalog=DesignCatalog())
    mesh=trimesh.load_mesh(tmp_path/'result/geometry.stl',process=True)
    assert mesh.is_watertight and mesh.body_count==1
    # Independent mesh-volume check; rings are exact annular solids apart from discretization.
    rings=math.pi*((17.4**2-15**2)+(30**2-27.6**2))*20
    core=math.pi*(27.6**2-17.4**2)*20
    assert (mesh.volume-rings)/core==pytest.approx(.3,abs=.025)
    assert receipt['provider_metadata']['effective_layout']['radial_pitch_mm']==14


def test_nested_void_shell_configuration_keeps_existing_strict_mesh_rejection(tmp_path):
    # Layout/VF do not certify arbitrary mappings. This combination leaves tiny
    # enclosed shells at the ring/core junction; no global quality rule is relaxed.
    req=request(placement_mode='cylindrical_cells',cell_height_mm=20,cell_radius_mm=12,
                arc_count=8,density_mode='volume_fraction',target_volume_fraction=.4)
    with pytest.raises(Exception,match='disconnected_components'):
        generate_geometry(req,tmp_path/'result',identity={},catalog=DesignCatalog())


def test_layout_can_show_fine_grid_without_accepting_unmeshable_stl(tmp_path):
    from workspaces.design.service import DesignService
    service=DesignService(tmp_path/'memory',tmp_path/'artifacts')
    req=request(circumferential_repeats=64,radial_cells=8,axial_cells=8,iso_half_band=.05)
    try:
        assert service.layout(req)['geometry_validated'] is False
        with pytest.raises(Exception,match='resource budget'): service.validate(req)
    finally: service.shutdown()
