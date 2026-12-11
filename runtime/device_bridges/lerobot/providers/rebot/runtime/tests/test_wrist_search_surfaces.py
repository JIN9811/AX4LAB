import math

import numpy as np
import pytest

from rebot_vr_mock.foundation_grasp import model_candidates
from rebot_vr_mock.grasp_search import Region, observation_candidates, observation_poses
from rebot_vr_mock.table_registration import register_capture
from rebot_vr_mock.tri_view import camera_candidates
from rebot_vr_mock.yolo_grasp import approach_candidates, prepare_rgbd


def test_layout_footprints_and_legacy_round_trip():
    assert Region().dump() == dict(x=.35, y=0., yaw=0., size=.3)
    bed = Region(x=1.1, y=-.7, yaw=math.pi/2, size=.20, depth=.10, z=.24, surface='printer_right')
    assert Region(**bed.dump()) == bed
    assert bed.contains(np.array([[1.14,-.61,.26], [1.16,-.67,.26], [1.14,-.61,.02]])).tolist() == [True,False,False]
    np.testing.assert_allclose(bed.corners().min(0), [1.05, -.8])
    full_table = Region(x=.28, size=.545, depth=.9, surface='table')
    assert full_table.contains(np.array([.28,.44,.03]))
    pan = Region(x=.85,y=.6,z=.18,size=.13,surface='scale_pan',circle=True)
    assert pan.contains(np.array([[.85,.66,.21],[.90,.65,.21]])).tolist() == [True,False]


def test_observation_looks_at_raised_bed_and_respects_both_dimensions():
    bed=Region(x=1.1,y=-.7,z=.24,size=.20,depth=.10,yaw=math.pi/2,surface='printer_right')
    cams=observation_poses(bed)
    np.testing.assert_allclose(cams[1][:3,3], [1.125,-.75,.49])
    planning=list(observation_candidates(bed,1))
    assert any(np.allclose(pose, cams[1]) for pose in planning)
    for cam in planning:
        direction = np.array([1.1,-.7,.275])-cam[:3,3]
        np.testing.assert_allclose(cam[:3,2],direction/np.linalg.norm(direction),atol=1e-10)


@pytest.mark.parametrize("name", ["printer_left", "printer_right", "scale_pan"])
def test_distant_surfaces_offer_front_wrist_poses_and_overhead_alternative_in_first_batch(name):
    region = Region(x=.85, y=.26, z=.42, size=.256, yaw=math.pi/2, surface=name)
    center = np.array([.85, .26, .455])
    cameras = [next(observation_candidates(region, i)) for i in range(5)]
    front = np.array([1., 0.]) if name.startswith("printer_") else -center[:2] / np.linalg.norm(center[:2])
    offsets = [camera[:3, 3] - center for camera in cameras]
    assert offsets[0][:2] @ front > .25
    assert any(np.linalg.norm(offset[:2]) < 1e-9 for offset in offsets)
    for camera, offset in zip(cameras, offsets):
        distance = np.linalg.norm(offset)
        assert .07 < distance < .50 and offset[2] > 0.
        np.testing.assert_allclose(camera[:3, 2], -offset / distance, atol=1e-10)


def test_equipment_views_respect_a_configured_overhead_obstruction():
    enclosed = Region(x=.65, y=.0, size=.13, z=.28, surface='scale_pan', circle=True, ceiling=.005)
    assert all(not list(observation_candidates(enclosed, i)) for i in range(5))


def test_utm_ray_clears_the_larger_upper_platen_radius():
    platen = Region(x=0., y=0., size=.148, surface='utm_platen', circle=True, ceiling=.03)
    start = np.array([0., 0., .015])
    assert not platen.ray_clear(start, np.array([.149, 0., .045]))
    assert platen.ray_clear(start, np.array([.152, 0., .045]))


def test_platen_observations_see_under_upper_disk_and_closed_gap_has_no_view():
    kwargs=dict(x=-.32,y=.015,z=.082,size=.148,surface='utm_platen',circle=True)
    platen=Region(**kwargs,ceiling=.03)
    center=np.array([platen.x,platen.y,platen.z+.015])
    for cams in [list(observation_candidates(platen,0)), list(camera_candidates(center,'front',region=platen))]:
        assert cams
        for camera in cams:
            delta=camera[:3,3]-center
            radius=np.linalg.norm(delta[:2])
            assert radius>.074
            assert center[2]+delta[2]*.074/radius < platen.z+.03
            np.testing.assert_allclose(camera[:3,2],-delta/np.linalg.norm(delta),atol=1e-9)
    closed=Region(**kwargs,ceiling=.004)
    assert not list(observation_candidates(closed,0))
    assert not list(camera_candidates(center,'right',region=closed))


def test_registered_pan_uses_only_its_disk_and_restores_support_in_world():
    region=Region(x=1.0,y=.61,z=.28,size=.13,circle=True,surface='scale_pan')
    xx,yy=np.meshgrid(np.linspace(.91,1.09,91),np.linspace(.52,.70,91))
    rr=(xx-1)**2+(yy-.61)**2
    inside=rr<.065**2
    # Green/grey support with 14mm nominal hand-eye error. A broad, nearby
    # parallel plate surrounds it, and a red target occludes its middle.
    zz=np.where(inside,.294,.310)
    rgb=np.full((*xx.shape,3),120,np.uint8)
    target=rr<.016**2
    zz[target]+=.026
    rgb[target]=[210,18,20]
    nominal=np.diag([1.,-1.,-1.,1.])
    nominal[:3,3]=[1.,.61,.56]
    xyz=(np.stack([xx,yy,zz],axis=-1)-nominal[:3,3])@nominal[:3,:3]
    valid=np.ones(xx.shape,bool)
    meta=register_capture(xyz,rgb,valid,{'world_camera':nominal.tolist()},region)
    w=np.array(meta['world_camera'])
    world=xyz@w[:3,:3].T+w[:3,3]
    np.testing.assert_allclose(world[inside & ~target,2],.28,atol=1e-7)
    assert meta['table_registration']['surface']=='scale_pan'
    assert meta['table_registration']['support_z_m']==.28
    _,_,retained=prepare_rgbd(rgb,xyz,valid,w,region)
    np.testing.assert_array_equal(retained,target)
    with pytest.raises(ValueError,match='already'):
        register_capture(xyz,rgb,valid,meta,region)
    with pytest.raises(ValueError):
        register_capture(xyz,rgb,valid & ~inside,{'world_camera':nominal.tolist()},region)


def test_upper_platen_or_specimen_top_cannot_stand_in_for_lower_support():
    region=Region(x=-.32,y=0.,z=.08,size=.148,circle=True,surface='utm_platen',ceiling=.03)
    xx,yy=np.meshgrid(np.linspace(-.38,-.26,61),np.linspace(-.06,.06,61))
    xyz=np.stack([xx,yy,np.full_like(xx,.11)],axis=-1)
    with pytest.raises(ValueError):
        register_capture(xyz,np.full(xyz.shape,100),np.ones(xx.shape,bool),{'world_camera':np.eye(4).tolist()},region)


def test_cad_bottom_and_all_grasp_alternatives_use_selected_support():
    from rebot_vr_mock.foundation_grasp import supported_geometry
    bed=Region(x=.9,y=.5,z=.30,size=.256,depth=.256,surface='printer_left')
    pose=np.eye(4);pose[:3,3]=[.9,.5,.312]
    bounds=np.array([[-.013]*3,[.013]*3])
    corrected,support,geometry=supported_geometry(pose,bounds,bed,.003,.001,[0.,.01])
    assert corrected[2,3] == pytest.approx(.313001)
    assert support['table_z_m'] == pytest.approx(.30)
    np.testing.assert_allclose(geometry['dimensions_m'],[.026]*3)
    off=pose.copy();off[2,3]+=.08
    with pytest.raises(ValueError):
        supported_geometry(off,bounds,bed,.003,.001,[0.,.01])
    blocked=Region(x=.9,y=.5,z=.30,size=.148,surface='utm_platen',circle=True,ceiling=.03)
    target=np.eye(4);target[:3,:3]=[[0,0,1],[0,1,0],[-1,0,0]];target[:3,3]=corrected[:3,3]
    points=np.tile(geometry['corners_world'],(8,1))
    assert model_candidates(corrected,bounds,region=bed)
    assert approach_candidates(target,points,region=bed)
    assert not model_candidates(corrected,bounds,region=blocked)
    assert not approach_candidates(target,points,region=blocked)
