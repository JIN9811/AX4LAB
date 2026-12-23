import json
from types import SimpleNamespace as NS
from pathlib import Path
import numpy as np
import pytest
from grasp_display_capture import read_plan_cloud, save_display, restore_display


def write_plan(folder):
    transform = np.eye(4)
    transform[:3, 3] = [.25, 0, 0]
    meta = dict(frame='d555_color_optical_frame', world_camera=transform.tolist(), capture_utc='2026-11-29T09:34:05+00:00')
    (folder/'metadata.json').write_text(json.dumps(meta))
    (folder/'verified-plan.json').write_text(json.dumps(dict(capture_utc=meta['capture_utc'], roi_center_m=[.25, 0.], roi_size_m=.30)))
    points = np.array([[[.01, .02, .03], [.06, .07, .001], [.8, .1, .03]]])
    np.savez(folder/'rgbd.npz', xyz=points, color=np.full(points.shape, 200, dtype=np.uint8), mask=np.ones((1,3), bool))
    np.save(folder/'target-mask.npy', np.array([[True, False, False]]))


def test_cloud_uses_plan_frame_once_and_bounds_background(tmp_path):
    write_plan(tmp_path)
    xyz, colors, target, source = read_plan_cloud(tmp_path)
    np.testing.assert_allclose(xyz[target], [[.26, .02, .03]])
    assert len(xyz) == 2 and source['frame'] == 'd555_color_optical_frame'
    np.testing.assert_allclose(colors, 200/255.)


def test_mismatched_capture_is_rejected(tmp_path):
    write_plan(tmp_path)
    report = tmp_path/'verified-plan.json'
    doc = json.loads(report.read_text());doc['capture_utc']='2026-11-29T10:00:00+00:00'
    report.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match='capture'):
        read_plan_cloud(tmp_path)


def test_unidentified_cache_is_only_used_to_recover_a_scene_object(tmp_path):
    path=tmp_path/'visualization-cloud.npz'
    data=dict(xyz=np.array([[.55,0,.02]]),color=np.ones((1,3)),target=np.ones(1,bool),object_world=np.eye(4))
    np.savez(path,**data)
    n=NS(a=NS(output=tmp_path), scene_points=[], scene_colors=[], scene_target=[], specimen_world=None)
    assert not restore_display(n) and n.scene_points==[]
    assert restore_display(n, recover_object=True) and n.scene_points==data['xyz'].tolist()


def test_new_cloud_survives_restart_with_capture_identity(tmp_path):
    write_plan(tmp_path)
    xyz,colors,mask,source=read_plan_cloud(tmp_path)
    n=NS(a=NS(output=tmp_path), scene_points=xyz.tolist(), scene_colors=colors.tolist(), scene_target=mask.tolist(), cloud_source=source, specimen_world=None)
    save_display(n)
    n.scene_points=[];n.cloud_source=None
    assert restore_display(n)
    assert n.cloud_source==source and np.allclose(np.asarray(n.scene_points)[mask],[[.26,.02,.03]])


def test_live_tracker_suppresses_missing_and_ambiguous_targets():
    from grasp_search_surfaces import CameraGrid, Surface
    intr = NS(fx=250.,fy=250.,ppx=80.,ppy=60.,width=160,height=120,coeffs=[0.]*5)
    transform = np.diag([1.,-1.,-1.,1.])
    transform[:3,3] = [.25,0.,1.]
    grid = CameraGrid(intr)
    pose = np.eye(4)
    c,s = np.cos(.2),np.sin(.2)
    pose[:2,:2] = [[c,-s],[s,c]]
    pose[0,3] = .25
    surface = Surface(pose,(.3,.3))
    def specimen(rgb,depth):
        return grid.red_points(rgb,depth,.001,transform).specimen(surface)
    rgb=np.zeros((120,160,3),np.uint8)
    depth=np.full((120,160),970,np.uint16)
    assert not len(specimen(rgb,depth))
    rgb[54:66,74:86,0]=200
    points=specimen(rgb,depth)
    np.testing.assert_allclose(np.median(points,axis=0),[.25,0,.03],atol=.003)
    rgb[38:48,55:65,0]=200
    assert not len(specimen(rgb,depth))
    assert not len(specimen(rgb,np.zeros_like(depth)))
