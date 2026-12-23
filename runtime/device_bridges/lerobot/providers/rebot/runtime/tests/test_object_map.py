import numpy as np
from rebot_vr_mock.object_map import ObjectMap, surface_samples, expected_gain

def test_layer_replacement_removes_old_object_and_keeps_other(tmp_path):
    m=ObjectMap(tmp_path);t=np.eye(4)
    m.replace('scale_01',t,np.array([[0.,0.,.08]]),np.array([[255,255,255]]),1.,'a')
    t[0,3]=.2
    m.replace('scale_01',t,np.array([[.2,0.,.08]]),np.array([[255,255,255]]),2.,'b')
    data=np.load(tmp_path/'scale_01.npz')
    np.testing.assert_allclose(data['points'],[[.2,0,.08]])
    assert data['revision']=='b' and len(data['points'])==1

def test_gain_declines_after_surface_observation():
    points,normals=surface_samples();cam=np.eye(4);cam[:3,:3]=np.diag([1,-1,-1]);cam[:3,3]=[0,0,.4]
    unseen=expected_gain(points,normals,cam,np.zeros(len(points),bool))
    seen=expected_gain(points,normals,cam,np.ones(len(points),bool))
    assert unseen>0 and seen==0

def test_invalid_cloud_rejected(tmp_path):
    import pytest
    with pytest.raises(ValueError):ObjectMap(tmp_path).replace('scale_01',np.eye(4),np.array([[np.nan,0,0]]),np.zeros((1,3)),1,'bad')

def test_multiview_fusion_uses_camera_transforms(tmp_path):
    import json
    from rebot_vr_mock.object_map import fused_object
    pose=np.eye(4);pose[:3,3]=[.5,0,0]
    world=np.array([[.5,0,.08],[.51,0,.08]])
    folders=[]
    for i,eye in enumerate([[.5,0,.4],[.6,0,.4]]):
        f=tmp_path/str(i);f.mkdir();cam=np.eye(4);cam[:3,:3]=np.diag([1,-1,-1]);cam[:3,3]=eye
        xyz=(world-cam[:3,3])@cam[:3,:3]
        np.savez(f/'rgbd.npz',xyz=xyz.reshape(1,2,3),color=np.full((1,2,3),200))
        (f/'metadata.json').write_text(json.dumps({'world_camera':cam.tolist()}));folders.append(f)
    points,colors=fused_object(folders,pose)
    assert len(points)==2
    np.testing.assert_allclose(points,world,atol=1e-8)

def test_tsdf_plane_uses_metric_depth(tmp_path):
    import json
    from rebot_vr_mock.object_map import tsdf_object
    pose=np.eye(4);pose[:3,3]=[.5,0,0]
    folders=[]
    height,width=48,64;fx=fy=100.;cx=31.5;cy=23.5
    for i,x in enumerate([.48,.50,.52]):
        f=tmp_path/str(i);f.mkdir();cam=np.eye(4);cam[:3,:3]=np.diag([1,-1,-1]);cam[:3,3]=[x,0,.4]
        y,u=np.indices((height,width));z=np.full((height,width),.32)
        xyz=np.stack([(u-cx)*z/fx,(y-cy)*z/fy,z],axis=-1).astype(np.float32)
        np.savez(f/'rgbd.npz',xyz=xyz,color=np.full((height,width,3),200,dtype=np.uint8))
        (f/'metadata.json').write_text(json.dumps({'world_camera':cam.tolist(),'intrinsics':[fx,fy,cx,cy]}));folders.append(f)
    points,colors=tsdf_object(folders,pose)
    assert len(points)>100
    assert abs(np.median(points[:,2])-.08)<.002


def test_capture_fusion_does_not_require_object_detection_or_pose(tmp_path):
    import json
    from rebot_vr_mock.object_map import merge_capture_clouds
    world=np.array([[.5,0,.08],[.51,0,.08]])
    folders=[]
    for i,x in enumerate((.5,.6)):
        folder=tmp_path/str(i);folder.mkdir();folders.append(folder)
        camera=np.eye(4);camera[:3,:3]=np.diag([1,-1,-1]);camera[:3,3]=[x,0,.4]
        xyz=((world-camera[:3,3])@camera[:3,:3]).reshape(1,2,3)
        np.savez(folder/'rgbd.npz',xyz=xyz,color=np.full((1,2,3),200,np.uint8),mask=np.ones((1,2),bool))
        (folder/'metadata.json').write_text(json.dumps({'world_camera':camera.tolist()}))
        (folder/'scale-detection.json').write_text(json.dumps({'detected':False}))
    points,colors=merge_capture_clouds(folders)
    np.testing.assert_allclose(points,world,atol=1e-8)
    assert colors.shape==(2,3)


def test_capture_fusion_respects_saved_depth_mask(tmp_path):
    import json
    from rebot_vr_mock.object_map import merge_capture_clouds
    np.savez(tmp_path/'rgbd.npz',xyz=np.array([[[.5,0,.2],[9.,9.,.2]]]),
             color=np.zeros((1,2,3),np.uint8),mask=np.array([[True,False]]))
    (tmp_path/'metadata.json').write_text(json.dumps({'world_camera':np.eye(4).tolist()}))
    points,_=merge_capture_clouds([tmp_path])
    np.testing.assert_allclose(points,[[.5,0,.2]])
