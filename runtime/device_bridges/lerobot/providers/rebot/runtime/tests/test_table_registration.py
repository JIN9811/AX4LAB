import copy
import numpy as np
import pytest
from rebot_vr_mock.table_registration import fit_table_alignment, register_capture
from rebot_vr_mock.grasp_geometry import grasp_targets
from rebot_vr_mock.grasp_search import Region

def table():
    x,y=np.meshgrid(np.linspace(.44,.74,40),np.linspace(-.09,.21,40))
    z=.026+.02*(x-.59)+.03*(y-.06)
    return np.stack([x,y,z],axis=-1)

def test_plane_alignment_is_rigid_and_anchors_the_table():
    p=table().reshape(-1,3)
    correction,report=fit_table_alignment(p,[.59,.06])
    aligned=p@correction[:3,:3].T+correction[:3,3]
    assert np.max(abs(aligned[:,2]))<1e-6
    assert np.allclose(correction[:3,:3].T@correction[:3,:3],np.eye(3))
    assert np.isclose(np.linalg.det(correction[:3,:3]),1.)
    assert np.allclose((correction@np.array([.59,.06,.026,1]))[:3],[.59,.06,0.])
    assert abs(report['height_at_anchor_m']-.026)<1e-6
    assert abs(np.linalg.norm(aligned[0]-aligned[-1])-np.linalg.norm(p[0]-p[-1]))<1e-9

def test_object_and_outliers_do_not_replace_the_table_plane():
    p=table().reshape(-1,3);rng=np.random.default_rng(8)
    clutter=rng.uniform([.44,-.09,.04],[.74,.21,.075],size=(400,3))
    correction,report=fit_table_alignment(np.r_[p,clutter],[.59,.06])
    aligned=p@correction[:3,:3].T+correction[:3,3]
    assert np.max(abs(aligned[:,2]))<.0002
    assert report['inlier_fraction']>.75

@pytest.mark.parametrize('points',[
    np.zeros((30,3)),
    np.c_[np.linspace(.44,.74,400),np.zeros(400),np.ones(400)*.026],
    np.c_[np.ones(400)*.59,np.linspace(-.1,.2,400),np.linspace(0,.3,400)],
    table().reshape(-1,3)+[0,0,.1],
])
def test_unreliable_plane_rejected(points):
    with pytest.raises(ValueError):fit_table_alignment(points,[.59,.06])

def test_capture_and_grasp_share_the_identical_correction():
    world=table();w=np.eye(4);w[:3,:3]=np.diag([1.,-1.,-1.]);w[:3,3]=[.59,.06,.3]
    xyz=(world-w[:3,3])@w[:3,:3];rgb=np.full(world.shape,150,dtype=np.uint8)
    meta={'world_camera':w.tolist(),'calibrated':False};original=copy.deepcopy(meta)
    aligned=register_capture(xyz,rgb,np.ones(world.shape[:2],bool),meta,Region(.59,.06))
    corrected=np.array(aligned['world_camera']);c=np.array(aligned['table_registration']['world_correction'])
    assert meta==original
    assert np.allclose(corrected,c@w)
    assert np.max(abs((xyz@corrected[:3,:3].T+corrected[:3,3])[...,2]))<1e-6
    grasp=np.zeros(17);grasp[1]=.04;grasp[3]=.02;grasp[4:13]=np.eye(3).ravel();grasp[13:16]=[.01,.02,.24]
    old,pre=grasp_targets(grasp,w,.08);new,new_pre=grasp_targets(grasp,corrected,.08)
    assert np.allclose(new,c@old)
    assert np.allclose(new_pre,c@pre)
    with pytest.raises(ValueError,match='already'):register_capture(xyz,rgb,np.ones(world.shape[:2],bool),aligned,Region(.59,.06))

def test_small_search_region_uses_surrounding_table_support():
    world=table();w=np.eye(4);w[:3,:3]=np.diag([1.,-1.,-1.]);w[:3,3]=[.59,.06,.3]
    result=register_capture((world-w[:3,3])@w[:3,:3],np.full(world.shape,150),
                            np.ones(world.shape[:2],bool),{'world_camera':w.tolist()},Region(.59,.06,size=.05))
    assert abs(result['table_registration']['height_at_anchor_m']-.026)<1e-6
