"""UTM wrist observations, no hardware or ROS spin."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from grasp_search import register_platen_grasps
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.table_registration import register_capture


def region():
    return Region(-.285, .01, size=.148, circle=True, surface='utm_platen', z=.085, depth=.148, ceiling=.367)


@pytest.mark.parametrize('side',['left','right'])
def test_occupied_rim_does_not_count_specimen_as_metal(side):
    q=region()
    y,x=np.indices((151,151))
    u,v=(x-75)*.001,(y-75)*.001
    h=q.z+.002+u*.03
    sample=np.stack((q.x+u,q.y+v,h),-1)
    rgb=np.full(sample.shape,148,np.uint8)
    red=(u if side=='left' else -u)>.017
    # Return one curved face on the outer band. Missing depth and coloured
    # specimen pixels must not vote on platen height.
    sample[red,2]=q.z+.006+((x[red]+3*y[red])%9)*.001
    rgb[red]=[213,54,41]
    valid=np.ones(x.shape,bool)
    result=register_capture(sample,rgb,valid,dict(world_camera=np.eye(4).tolist()),q,platen_rim=True)
    report=result['table_registration']
    assert report['height_at_anchor_m']==pytest.approx(q.z+.002,abs=.00001)
    assert report['reference']=='utm_platen_rim' and report['inlier_fraction']>.99
    assert report['excluded_foreground_points']>300
    assert not result['calibrated']
    with pytest.raises(ValueError):
        register_capture(sample,rgb,valid&red,dict(world_camera=np.eye(4).tolist()),q,platen_rim=True)


@pytest.mark.parametrize('case',['highlight','plain','flat','partial_target','isolated','tall','only_other','missing_mask'])
def test_unconfirmed_contact_keeps_obstacle_and_never_licenses_second_pick(tmp_path,case):
    q=region()
    y,x=np.indices((128,128))
    xyz=np.stack((q.x+(x-64)*.001,q.y+(y-64)*.001,np.full(x.shape,q.z)),axis=-1)
    color=np.full(xyz.shape,150,np.uint8)
    main=(x>=33)&(x<79)&(y>=43)&(y<86)
    other=(x>=87)&(x<97)&(y>=55)&(y<65)
    xyz[main,2]+=.016
    xyz[other,2]+=.009 if case=='flat' else .0068+.002*((x[other]+y[other])%2)
    if case=='tall':xyz[other,2]+=.007
    color[main]=[221,65,43]
    color[(x>=82)&(x<114)&(y>=39)&(y<85)]=[255,255,247]
    if case=='plain':color[other]=112
    if case=='isolated':
        color[~other&~main]=135
    valid=np.ones(x.shape,bool)
    np.savez(tmp_path/'rgbd.npz',xyz=xyz,color=color,mask=valid)
    rgbd=main.copy()
    if case=='partial_target':rgbd[60,91]=True
    frame=dict(source=str(tmp_path),xyz=xyz[valid],color=color[valid],target=rgbd[valid])
    if case=='missing_mask':frame['target']=np.zeros_like(frame['target'])
    logs=[]
    node=SimpleNamespace(region=q,capture_frames=[frame],log=lambda event,**d:logs.append((event,d)),
                         publish_lock=threading.RLock())
    meta=dict(world_camera=np.eye(4).tolist(),table_registration=dict(method='surface_plane_rigid_v1'))
    rows=np.zeros((3,17))
    rows[:,1:4]=[.045,.02,.01]
    rows[:,4:13]=np.eye(3).ravel()
    rows[:,13:16]=[xyz[60,91],xyz[60,76],xyz[60,47]]
    if case!='highlight':
        with pytest.raises(ValueError):
            register_platen_grasps(node,tmp_path,{},rows[:1] if case=='only_other' else rows,registered=meta)
        return
    kept,_=register_platen_grasps(node,tmp_path,{},rows,registered=meta)
    np.testing.assert_array_equal(kept,rows[2:])
    np.testing.assert_array_equal(frame['target'],main[valid])
    assert len(node.platen_obstacles)==1
    np.testing.assert_allclose(node.platen_obstacles[0],xyz[other])
    assert [d['rejected'] for e,d in logs if e=='PLATEN_OFF_MASK_CONTACT']==[1]
