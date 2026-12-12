import numpy as np
import pytest
from rebot_vr_mock.grasp_search import Region, observation_poses, detect_specimen, select_grasps, PreviewGate

def test_default_front_edge_is_200mm_not_center():
 r=Region();c=r.corners()
 assert np.allclose(c.min(0),[.2,-.15])
 assert np.allclose(c.max(0),[.5,.15])

def test_rotated_region_and_outside_table():
 r=Region(yaw=.5);assert r.contains(np.array([[.35,0,.03]])).item()
 with pytest.raises(ValueError):Region(x=.05)
 with pytest.raises(ValueError):Region(size=float('nan'))

def test_camera_looks_down_and_has_proper_rotation():
 poses=observation_poses(Region())
 assert len(poses)==5
 for t in poses:
  direction=np.array([.35,0,.035])-t[:3,3];direction/=np.linalg.norm(direction)
  assert np.allclose(t[:3,2],direction);assert np.isclose(np.linalg.det(t[:3,:3]),1)
  assert t[2,3]==.25

def test_red_target_uses_depth_and_region_not_black_gripper():
 rgb=np.zeros((20,20,3),dtype=np.uint8);xyz=np.zeros((20,20,3));xyz[:]=[.35,0,.23];w=np.eye(4);w[2,3]=-.2
 rgb[4:16,4:16]=[180,20,20]
 result=detect_specimen(rgb,xyz,w,Region(),min_pixels=30)
 assert result['detected'];assert result['mask'].sum()==144
 xyz[:]=[.8,0,.23]
 assert not detect_specimen(rgb,xyz,w,Region(),min_pixels=30)['detected']

def test_invalid_depth_and_tiny_target_fail():
 rgb=np.full((8,8,3),[200,0,0],dtype=np.uint8);xyz=np.full((8,8,3),np.nan)
 assert not detect_specimen(rgb,xyz,np.eye(4),Region())['detected']

def test_candidates_far_from_specimen_are_excluded():
 g=np.zeros((2,17));g[:,1]=.03;g[0,13:16]=[0,0,.2];g[1,13:16]=[1,0,.2]
 assert len(select_grasps(g,np.array([[0,0,.2]])))==1
 assert len(select_grasps(g,np.empty((0,3))))==0

def test_preview_invalidated_by_edit_movement_and_timeout():
 gate=PreviewGate();q={'left_joint1':0,'right_joint1':0}
 gate.approve(Region(),q,[0,2],now=10)
 assert gate.valid(Region(),q,now=11)
 assert not gate.valid(Region(x=.36),q,now=11)
 assert not gate.valid(Region(),dict(q,right_joint1=.1),now=11)
 assert not gate.valid(Region(),q,now=311)
 gate.clear();assert not gate.valid(Region(),q,now=11)

def test_candidates_preserve_view_direction_and_valid_rotation():
    from rebot_vr_mock.grasp_search import observation_candidates
    region=Region()
    for index in range(5):
        candidates=list(observation_candidates(region,index))
        assert len(candidates)==24
        for cam in candidates:
            direction=np.array([region.x,region.y,.035])-cam[:3,3]
            direction/=np.linalg.norm(direction)
            np.testing.assert_allclose(cam[:3,2],direction,atol=1e-12)
            np.testing.assert_allclose(cam[:3,:3].T@cam[:3,:3],np.eye(3),atol=1e-12)
            assert np.isclose(np.linalg.det(cam[:3,:3]),1.)



def test_one_specimen_remains_unique_across_missing_depth_and_diagonal_rgb_connection():
    from types import SimpleNamespace
    rgb=np.zeros((20,30,3),np.uint8)
    rgb[:8,:10,0]=200
    rgb[8:16,10:20,0]=200
    xyz=np.zeros_like(rgb,dtype=float);xyz[:,:,2]=.2
    xyz[:,4:6,2]=0.
    region=SimpleNamespace(contains=lambda pts: np.ones(pts.shape[:2],dtype=bool))
    result=detect_specimen(rgb,xyz,np.eye(4),region,require_unique=True)
    assert result['pixels']==144
    assert not result['mask'][:,4:6].any()


def test_distinct_specimens_still_fail_the_unique_gate():
    import pytest
    from types import SimpleNamespace
    rgb=np.zeros((20,30,3),np.uint8)
    rgb[:8,:10,0]=200
    rgb[8:16,13:23,0]=200
    xyz=np.zeros_like(rgb,dtype=float);xyz[:,:,2]=.2
    region=SimpleNamespace(contains=lambda pts: np.ones(pts.shape[:2],dtype=bool))
    with pytest.raises(ValueError,match='Multiple possible red specimens'):
        detect_specimen(rgb,xyz,np.eye(4),region,require_unique=True)
