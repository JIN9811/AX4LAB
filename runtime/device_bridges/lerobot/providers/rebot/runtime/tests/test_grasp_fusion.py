import numpy as np
from rebot_vr_mock.grasp_fusion import fuse_clouds, world_to_camera

def frame(xyz,target,w=None):
 return dict(xyz=np.asarray(xyz,float),color=np.tile([180,30,20],(len(xyz),1)),target=np.asarray(target,bool),world_camera=np.eye(4) if w is None else w)

def test_two_views_align_and_deduplicate():
 w=np.eye(4);w[0,3]=.1
 a=frame([[.301,0,.03]],[True]);b=frame([[.201,0,.03]],[True],w)
 xyz,rgb,target=fuse_clouds([a,b]);assert len(xyz)==1;assert target.all();assert np.allclose(xyz[0],[.301,0,.03])

def test_dense_target_sparse_background():
 p=np.array([[.1+i*.001,0,.02] for i in range(20)])
 xyz,rgb,target=fuse_clouds([frame(np.r_[p,p+[.1,0,0]],[True]*20+[False]*20)])
 assert target.sum()==20;assert (~target).sum()<=4

def test_nonfinite_rejected_and_color_preserved():
 xyz,rgb,target=fuse_clouds([frame([[0,0,.2],[np.nan,0,0]],[True,True])])
 assert len(xyz)==1;assert np.array_equal(rgb[0],[180,30,20])

def test_roundtrip_camera_transform():
 w=np.eye(4);w[:3,:3]=[[0,-1,0],[1,0,0],[0,0,1]];w[:3,3]=[.2,.1,.3]
 p=np.array([[.4,.5,.6]])
 q=world_to_camera(p,w);assert np.allclose(q@w[:3,:3].T+w[:3,3],p)
