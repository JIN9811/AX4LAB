"""Perception/MoveIt boundary tests; no ROS, camera, or motor access."""
import numpy as np
import pytest
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.yolo_grasp import prepare_rgbd, world_targets, display_grasp


def test_rgb_order_depth_units_and_table_holes():
    rgb=np.array([[[210,20,10],[40,50,60]]],dtype=np.uint8)
    xyz=np.array([[[0.,0.,.17],[0.,0.,.20]]])
    w=np.diag([1.,-1.,-1.,1.]);w[:3,3]=[.35,0.,.20]
    bgr,depth,valid=prepare_rgbd(rgb,xyz,np.ones((1,2),bool),w,Region())
    assert bgr[0,0].tolist()==[10,20,210]
    assert depth[0,0]==pytest.approx(170.)
    assert depth[0,1]==0 # table visible through a porous specimen is not grasp depth
    assert valid.tolist()==[[True,False]]


def test_world_tcp_no_graspnet_insertion_and_pregrasp_away_from_object():
    w=np.diag([1.,-1.,-1.,1.]);w[:3,3]=[.35,0.,.20]
    # Local tool X points forward along the camera's optical +Z.
    rotation=np.array([[0.,1.,0.],[0.,0.,1.],[1.,0.,0.]])
    target,pre=world_targets([.01,.02,.17],rotation,w,.08)
    assert np.allclose(target[:3,3],[.36,-.02,.03])
    assert np.allclose(target[:3,0],[0.,0.,-1.])
    assert np.allclose(pre[:3,3],[.36,-.02,.11])
    g=display_grasp(.8,.035,rotation,[.01,.02,.17])
    assert g.shape==(17,) and g[3]==0
    assert np.allclose(g[13:16],[.01,.02,.17])


def test_bad_geometry_rejected():
    with pytest.raises(ValueError):world_targets([0,0,np.nan],np.eye(3),np.eye(4),.08)
    with pytest.raises(ValueError):world_targets([0,0,.2],np.diag([1,1,-1]),np.eye(4),.08)
    with pytest.raises(ValueError):world_targets([0,0,.2],np.eye(3),np.eye(4),-.08)


def test_empty_depth_cannot_create_target_points():
    bgr,depth,valid=prepare_rgbd(np.zeros((2,2,3),np.uint8),np.zeros((2,2,3)),np.zeros((2,2),bool),np.eye(4),Region())
    assert not valid.any() and not depth.any()


def test_tabletop_variants_keep_point_and_measure_both_closing_directions():
    from rebot_vr_mock import yolo_grasp
    # 20 x 40 mm object centred at (.4, .1, .03); +Y is the short closing axis.
    t=np.eye(4);t[:3,:3]=np.array([[0.,0.,1.],[0.,1.,0.],[-1.,0.,0.]])
    t[:3,3]=[.4,.1,.03]
    offsets=np.array(np.meshgrid([-.02,.02],[-.01,.01],[-.005,.005])).reshape(3,-1).T
    points=np.tile(offsets+t[:3,3],(6,1))
    options=yolo_grasp.approach_candidates(t,points,.08,[0,30,-30],.08)
    assert len(options)>2
    assert np.array_equal(options[0]['target'],t)
    for c in options:
        target,pre=c['target'],c['pre']
        assert np.array_equal(target[:3,3],t[:3,3])
        assert np.allclose(target[:3,:3].T@target[:3,:3],np.eye(3))
        assert np.linalg.det(target[:3,:3])==pytest.approx(1.)
        assert np.allclose(pre[:3,3],t[:3,3]-.08*target[:3,0])
        assert pre[2,3]>target[2,3]
        span=2*np.max(np.abs((points-t[:3,3])@target[:3,1]))
        assert c['width_m']>=span-1e-10
    long=next(c for c in options if c['edge']=='long' and c['tilt_deg']==-30 and not c['flipped'])
    assert long['width_m']==pytest.approx(.04)
    assert np.allclose(long['target'][:3,1],[-1.,0.,0.])
    assert np.dot(long['target'][:3,0],[0,0,-1])==pytest.approx(np.cos(np.pi/6))
    # A rotation to the long edge must not reuse the narrower official width.
    narrow=yolo_grasp.approach_candidates(t,points,.08,[0,30,-30],.03)
    assert all(c['edge']!='long' for c in narrow)


def test_approach_variants_reject_bad_cloud_or_unbounded_tilt():
    from rebot_vr_mock import yolo_grasp
    t=np.eye(4);points=np.zeros((48,3))
    with pytest.raises(ValueError):yolo_grasp.approach_candidates(t,np.empty((0,3)))
    with pytest.raises(ValueError):yolo_grasp.approach_candidates(t,points,tilt_degrees=[70])
    with pytest.raises(ValueError):yolo_grasp.approach_candidates(np.array(1.),points)


def test_object_component_removes_detached_depth_specks_before_box_fitting():
    from rebot_vr_mock import yolo_grasp
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    x,y,z=np.meshgrid(np.linspace(-.01,.01,11),np.linspace(-.015,.015,16),np.linspace(.007,.03,13))
    body=np.stack([x.ravel()+.55,y.ravel()+.05,z.ravel()],axis=1)
    points=np.r_[body,[[.55,.05,.081],[.5505,.05,.081]]].reshape(1,-1,3)
    mask=np.ones(points.shape[:2],bool)
    clean,report=yolo_grasp.clean_object_mask(points,mask)
    assert clean[0,:len(body)].all() and not clean[0,-2:].any()
    assert mask.all() # raw input remains untouched
    assert report['removed_points']==2
    _,dims=fit_specimen_box(points[clean])
    assert dims[2]==pytest.approx(.025)


def test_two_comparable_components_are_not_silently_relabelled_as_one_specimen():
    from rebot_vr_mock import yolo_grasp
    xyz=np.array([[x,y,.03] for x in np.linspace(0,.01,12) for y in np.linspace(0,.01,12)])
    xyz=np.r_[xyz,xyz+[.05,0,0]].reshape(1,-1,3)
    with pytest.raises(ValueError,match='dominant'):
        yolo_grasp.clean_object_mask(xyz,np.ones(xyz.shape[:2],bool))
