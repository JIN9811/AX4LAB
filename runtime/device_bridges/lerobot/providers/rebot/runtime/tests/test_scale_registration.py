import math
from pathlib import Path
import numpy as np
import pytest

from rebot_vr_mock.scale_scene import validated_pose

ROOT=Path(__file__).resolve().parents[1]
MESH=ROOT/'assets/cas_mwii_plus_300/preview_mesh.npz'

def samples():
    # Deterministic CAD triangle samples, independent of the registration code.
    with np.load(MESH) as data:
        triangles=np.concatenate([data[f'{i}_v'][data[f'{i}_f']] for i in range(len(data.files)//3)])
    area=np.linalg.norm(np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0]),axis=1)
    rng=np.random.default_rng(24);tri=triangles[rng.choice(len(area),18000,p=area/area.sum())]
    a=np.sqrt(rng.random((len(tri),1)));b=rng.random((len(tri),1))
    p=(1-a)*tri[:,0]+a*(1-b)*tri[:,1]+a*b*tri[:,2]
    return p[p[:,2]>.02]

def test_icp_recovers_pose_from_noisy_partial_cloud_and_wrong_detector_seed():
    from rebot_vr_mock.scale_registration import register_cloud
    truth=validated_pose(.66,-.28,.12);local=samples();local=local[local[:,0]<.10]
    points=local@truth[:3,:3].T+truth[:3,3]
    rng=np.random.default_rng(31);points+=rng.normal(0,.0004,points.shape)
    points=np.r_[points,rng.uniform([.52,-.4,.02],[.79,-.16,.13],(600,3))]
    seed=validated_pose(.668,-.286,.21)
    result=register_cloud(points,MESH,seed)
    assert result['detected'] and result['method']=='fused_cloud_model_icp_v1'
    pose=np.array(result['world_scale'])
    assert np.linalg.norm(pose[:2,3]-truth[:2,3])<.002
    assert abs(math.atan2(pose[1,0],pose[0,0])-.12)<math.radians(1)
    assert pose[2,3]==0 and np.allclose(pose[2,:3],[0,0,1])

def test_unobservable_flat_patch_is_not_accepted_as_a_pose():
    from rebot_vr_mock.scale_registration import register_cloud
    x,y=np.meshgrid(np.linspace(.67,.70,30),np.linspace(-.29,-.26,30))
    points=np.c_[x.ravel(),y.ravel(),np.full(x.size,.083)]
    with pytest.raises(ValueError,match='[Oo]bserv|[Ii]nsufficient|[Uu]nconstrained'):
        register_cloud(points,MESH,validated_pose(.66,-.28,0))

@pytest.mark.parametrize('bounds,z', [((.67,.70,-.29,-.26),.10),((.60,.76,-.33,-.23),.095)])
def test_measured_reference_rejects_flat_source_despite_noisy_reference_normals(bounds,z):
    from rebot_vr_mock.scale_registration import register_cloud
    x,y=np.meshgrid(np.linspace(bounds[0],bounds[1],160),np.linspace(bounds[2],bounds[3],100))
    points=np.c_[x.ravel(),y.ravel(),np.full(x.size,z)]
    with pytest.raises(ValueError,match='[Oo]bserv|[Ii]nsufficient|[Uu]nconstrained'):
        register_cloud(points,ROOT/'assets/cas_mwii_plus_300/registration-reference.npz',validated_pose(.66,-.28,0))

def test_empty_cloud_cannot_fall_back_to_detector_pose():
    from rebot_vr_mock.scale_registration import register_cloud
    with pytest.raises(ValueError):register_cloud(np.empty((0,3)),MESH,validated_pose(.66,-.28,0))

def test_seed_uses_detections_for_initialization_without_pose_consensus_gate():
    from rebot_vr_mock.scale_registration import initial_pose
    detections=[{'detected':True,'world_scale':validated_pose(.66,-.28,math.radians(v)).tolist()} for v in [2.2,2.4,9.9,2.3]]
    seed=initial_pose(detections)
    assert abs(math.degrees(math.atan2(seed[1,0],seed[0,0]))-2.4)<.3
    with pytest.raises(ValueError):initial_pose([{'detected':False}])


def test_measured_reference_recovers_known_movement():
    from rebot_vr_mock.scale_registration import register_cloud
    reference=ROOT/'assets/cas_mwii_plus_300/registration-reference.npz'
    local=np.load(reference)['points'][::2]
    truth=validated_pose(.65,-.25,.08);seed=validated_pose(.658,-.254,.14)
    points=local@truth[:3,:3].T+truth[:3,3]
    points+=np.random.default_rng(10).normal(0,.0003,points.shape)
    result=register_cloud(points,reference,seed);pose=np.array(result['world_scale'])
    assert result['registration']['model']=='measured_reference'
    assert np.linalg.norm(pose[:2,3]-truth[:2,3])<.002
    assert abs(math.atan2(pose[1,0],pose[0,0])-.08)<math.radians(1)


@pytest.mark.parametrize('field,value',[('fitness',float('nan')),('fitness',1.1),('inlier_rmse_m',.02),('observability_ratio',0.),('converged',False),('inlier_points',12),('inlier_points',float('nan')),('source_rank_ratio',0.),('source_extent_m',[.03,.03,0.]),('source_extent_m',[.2,.15,float('nan')])])
def test_failed_or_nonfinite_registration_is_not_publishable(field,value):
    from rebot_vr_mock.scale_registration import validate_registration,METHOD
    result={'method':METHOD,'detected':True,'world_scale':validated_pose(.66,-.28,0).tolist(),
            'registration':dict(fitness=.9,inlier_rmse_m=.002,observability_ratio=.1,source_extent_m=[.2,.15,.05],source_rank_ratio=.02,converged=True,
                                inlier_points=500,translation_correction_m=.005,yaw_correction_rad=.02)}
    result['registration'][field]=value
    with pytest.raises(ValueError):validate_registration(result)
