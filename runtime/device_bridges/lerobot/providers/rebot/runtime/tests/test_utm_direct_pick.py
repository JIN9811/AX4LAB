"""UTM left: RGB-D specimen targeting with full collision geometry, no hardware."""
import json
import threading
from types import SimpleNamespace as NS

import numpy as np
import pytest
import grasp_search
import specimen_observation
from grasp_pick import PickMixin
from grasp_search import Search
from rebot_vr_mock.grasp_search import Region


def node(tmp_path):
    return NS(side='left', region=Region(-.285, .01, size=.148, circle=True, surface='utm_platen',
              z=.085, depth=.148, ceiling=.367), a=NS(grasp_backend='graspnet', output=tmp_path, runtime=tmp_path),
              log=lambda *a, **k: None, run_dir=tmp_path, capture_frames=[], publish_lock=threading.RLock(),
              server=NS(applyChanges=lambda: None))


def test_right_platen_recovery_encloses_entire_cloud_in_one_shared_mtc_box(tmp_path):
    from moveit_msgs.msg import PlanningScene
    from scipy.spatial.transform import Rotation
    from mtc_printer_pick import graspnet_choices
    from grasp_place import matrix
    n = node(tmp_path)
    n.side = 'right'
    n.direct_platen_pick = True
    n.pick_scene = None
    n.pick_service = lambda *_: NS(scene=PlanningScene())
    n.pick_world_object = PickMixin.pick_world_object.__get__(n)
    angle = np.linspace(0, 2*np.pi, 360, endpoint=False)
    rot = Rotation.from_euler('z', 45, degrees=True).as_matrix()
    pts = np.column_stack((.041*np.cos(angle), .058*np.sin(angle), .003*np.sin(3*angle))) @ rot.T
    pts += [-.285, -.015, .11]
    n.fused = pts, np.zeros_like(pts), np.ones(len(pts), bool)
    n.scene_points, n.scene_colors, n.scene_target = n.fused
    n.capture_frames = [dict(platen_contacts=pts)]
    n.platen_obstacles = []
    preview = n.pick_world_object(apply=False, measured_fingers_only=True)
    raw = n.specimen_world.copy()
    raw[:3,:3] = Rotation.from_euler('xyz', [71,29,155], degrees=True).as_matrix()
    n.candidates = [([.9,.07], raw, raw, {})]
    n.pick_candidate_reachable = lambda t, *_args, **_kwargs: t[0,0] < -.8 and .37 < t[1,0] < .41
    diff, choices, targets, _ = graspnet_choices(n, n.region, {}, preview, len(pts))
    obj = diff.world.collision_objects[0]
    box = matrix(obj.primitive_poses[0])
    dims = np.array(obj.primitives[0].dimensions)
    target = targets[choices[0]['index']][1]
    assert abs(target[:3,1] @ box[:3,1]) == pytest.approx(1.)
    assert dims[1] < .096
    assert np.all(np.abs((pts-box[:3,3]) @ box[:3,:3]) <= dims/2-.00099999)
    assert box[2,3]-dims[2]/2 == pytest.approx(.085)
    np.testing.assert_allclose(n.specimen_world, box, atol=1e-10)
    np.testing.assert_allclose(n.pick_object.primitives[0].dimensions, dims)


def test_platen_uses_rgb_depth_for_grasp_targets_but_preserves_all_collision_points(tmp_path, monkeypatch):
    n = node(tmp_path)
    y, x = np.indices((80, 100))
    xyz = np.stack([-.285+(x-50)*.001, .01+(y-40)*.001, np.full(x.shape,.085)],axis=-1)
    # Flat coloured specimen with a connected low grey edge tail and a high return.
    xyz[25:55,20:80,2] += .024
    xyz[25:55,80:88,2] += np.linspace(.023,.016,8)
    xyz[10:16,34:44,2] += .10
    color = np.full(xyz.shape, 120, np.uint8)
    color[25:55,20:80] = [28,62,220]
    np.savez(tmp_path/'rgbd.npz', xyz=xyz, color=color, mask=np.ones(x.shape, bool))
    (tmp_path/'metadata.json').write_text(json.dumps(dict(world_camera=np.eye(4).tolist(), joints={})))
    def register(xyz,color,valid,meta,region,*,platen_rim):
        assert platen_rim
        return dict(meta,table_registration=dict(method='fixture'))
    monkeypatch.setattr(grasp_search, 'register_capture', register)
    monkeypatch.setattr(grasp_search, 'detect_specimen', lambda *a, **k: pytest.fail('extra detector'))
    calls = []
    def infer(args, timeout):
        calls.append(args)
        np.save(tmp_path/'fused/grasps.npy', np.empty((0, 17)))
    n.subprocess = infer
    n.publish = lambda: None
    def capture(**kwargs):
        Search.publish_capture(n, tmp_path)
        Search.add_capture(n, tmp_path, 0)
        Search.infer_fused(n)
    n._single_pick = capture
    PickMixin.single_pick(n, plan_only=True)
    assert len(calls)==1 and '--target-mask' in calls[0]
    assert '--sample-tilts' in calls[0] and int(calls[0][calls[0].index('--yaw-samples')+1]) > 1
    roi=np.load(calls[0][calls[0].index('--target-mask')+1]).reshape(x.shape)
    assert roi[40,21] and roi[40,78]
    assert not roi[40,86] and not roi[12,40] and not roi[0,0]
    with np.load(tmp_path/'fused/rgbd.npz') as scene:
        assert scene['mask'].sum()==8000
        np.testing.assert_allclose(scene['xyz'].reshape(xyz.shape),xyz,atol=1e-7)
    assert not n.candidates and n.phase == 'FOUND_NO_GRASP'
    assert not getattr(n, 'direct_platen_pick', False)


def test_verify_neutral_lift_still_requires_measurement(tmp_path, monkeypatch):
    n = node(tmp_path)
    expected = np.eye(4)
    expected[:3, 3] = [-.285, .01, .16]
    xyz = np.stack(np.meshgrid(*[np.linspace(-.02,.02,8)]*3), -1).reshape(-1,3) + expected[:3, 3]
    monkeypatch.setattr(specimen_observation, 'capture_frame', lambda *a, **k: dict(world_camera=np.eye(4)))
    monkeypatch.setattr(specimen_observation, 'detect_specimen', lambda *a, **k: pytest.fail('color detector'))
    def measure(valid):
        np.savez(tmp_path/'rgbd.npz', xyz=xyz, color=np.zeros_like(xyz), mask=np.full(len(xyz), valid))
        return specimen_observation.measure(n, 'left', tmp_path, expected, [.04]*3, False)[0]
    def pick(**kwargs):
        assert np.allclose(measure(True).center, expected[:3, 3])
        with pytest.raises(ValueError):
            measure(False)
    n._single_pick = pick
    n.return_scan_home = lambda: None
    PickMixin.single_pick(n)


def test_platen_observes_from_base_side_and_resets_on_failure(tmp_path):
    n = node(tmp_path)
    events = []
    n.state = lambda ready: ({}, {'right_joint1': .3})
    n.pick_check = lambda: ({}, {})
    n.tcp_camera = np.eye(4)
    def preview(camera):
        center = np.array([n.region.x, n.region.y, n.region.z + .035])
        eye = camera[:3,3]
        assert np.linalg.norm(eye[:2] - center[:2]) == pytest.approx(.188)
        assert np.linalg.norm(eye[:2]) == pytest.approx(np.linalg.norm(center[:2]) - .188)
        assert eye[2] == pytest.approx(.340)
        assert n.region.ray_clear(center, eye)
        assert np.allclose(camera[:3,2], (center-eye)/np.linalg.norm(center-eye))
        return NS(error_code=NS(val=1), trajectory=NS(joint_trajectory=NS(points=[1])))
    n.preview_one = preview
    n.execute = lambda t, other: events.append(('observe', other))
    n.settle = lambda other: None
    def capture(index):
        events.append('capture')
        raise RuntimeError('no frame')
    n.capture = capture
    n._single_pick = lambda **kw: PickMixin._single_pick(n, **kw)
    n.return_scan_home = lambda: events.append('home')
    with pytest.raises(RuntimeError, match='no frame'):
        PickMixin.single_pick(n)
    assert events == [('observe', {'right_joint1': .3}), 'capture', 'home']
    assert not n.direct_platen_pick


def test_platen_camera_pullback_cannot_cross_the_base():
    from grasp_pick import platen_view
    near = Region(-.16, 0., size=.148, circle=True, surface='utm_platen',
                  z=.085, depth=.148, ceiling=.367)
    with pytest.raises(RuntimeError):
        platen_view(near)


@pytest.mark.parametrize('side,surface,backend,options', [
    ('right', 'utm_platen', 'graspnet', {}),
    ('left', 'table', 'graspnet', {}),
    ('left', 'utm_platen', 'graspnet', {'place': True}),
    ('left', 'utm_platen', 'graspnet', {'scan_only': True}),
    ('left', 'utm_platen', 'yolo_obb', {}),
])
def test_other_pick_modes_do_not_change(tmp_path, side, surface, backend, options):
    n = node(tmp_path)
    n.side, n.region, n.a.grasp_backend = side, NS(surface=surface), backend
    n.candidates = []
    active = []
    n._single_pick = lambda **kw: active.append(n.direct_platen_pick)
    n.return_scan_home = lambda: None
    PickMixin.single_pick(n, **options)
    assert active == [False]


def platen_node_with_points(tmp_path):
    n = node(tmp_path)
    n.direct_platen_pick = True
    xy = np.linspace(-.025, .025, 12)
    points = np.stack(np.meshgrid(xy, xy, [.007, .05]), -1).reshape(-1,3)
    points += [n.region.x, n.region.y, n.region.z]
    n.scene_points = points
    n.scene_colors = np.zeros_like(points)
    n.scene_target = np.ones(len(points), bool)
    n.fused = points, n.scene_colors, n.scene_target
    return n


def test_platen_collision_body_reaches_registered_support(tmp_path):
    from moveit_msgs.msg import PlanningScene
    n = platen_node_with_points(tmp_path)
    n.pick_scene = None
    n.pick_service = lambda client, req: NS(scene=PlanningScene())
    n.platen_obstacles=[n.scene_points[:60]+[.05,0.,0.]]
    scene=PickMixin.pick_world_object(n, apply=False)
    specimen, obstacle = scene.world.collision_objects
    assert obstacle.id != specimen.id and obstacle.primitives
    assert obstacle.id not in scene.allowed_collision_matrix.entry_names
    height = n.pick_object.primitives[0].dimensions[2]
    assert n.specimen_world[2, 3] - height/2 == pytest.approx(n.region.z)
    assert height >= .05


@pytest.mark.parametrize('stale', [False, True])
def test_clear_platen_removes_only_existing_returns(tmp_path, stale):
    from moveit_msgs.msg import CollisionObject, PlanningScene, PlanningSceneComponents
    n = platen_node_with_points(tmp_path)
    n.pick_scene, n.pick_apply = object(), object()
    extra = 'utm_platen_other_returns'
    changes = []
    def service(client, req):
        if client is n.pick_scene:
            scene = PlanningScene()
            if stale and req.components.components & PlanningSceneComponents.WORLD_OBJECT_NAMES:
                scene.world.collision_objects.append(CollisionObject(id=extra))
            return NS(scene=scene)
        assert client is n.pick_apply
        changes.extend((o.id, o.operation) for o in req.scene.world.collision_objects)
        return NS(success=stale or (extra, CollisionObject.REMOVE) not in changes)
    n.pick_service = service
    PickMixin.pick_world_object(n, measured_fingers_only=True)
    expected = [('grasp_search_specimen', CollisionObject.ADD)]
    if stale:
        expected.append((extra, CollisionObject.REMOVE))
    assert changes == expected


@pytest.mark.parametrize('phase', ['PICK_APPROACH', 'PICK_LIFT', 'PICK_VERIFY'])
def test_no_auto_home_when_payload_is_uncertain(tmp_path, phase):
    n = node(tmp_path)
    def partial_pick(**options):
        n.phase = phase
        raise RuntimeError('payload unconfirmed')
    n._single_pick = partial_pick
    n.return_scan_home = lambda: pytest.fail('unexpected return with uncertain grasp')
    with pytest.raises(RuntimeError, match='payload unconfirmed'):
        PickMixin.single_pick(n)
    assert not n.direct_platen_pick


@pytest.mark.parametrize("closed", [False, True])
def test_platen_centered_grasp_does_not_abort_on_tcp_distance_alone(tmp_path, closed):
    from grasp_pick import verify_platen_contact
    n = node(tmp_path)
    n.specimen_world = np.eye(4)
    n.pick_object = NS(primitives=[NS(dimensions=[.07628, .07694, .02212])])
    n.stop_unconfirmed_closure = lambda *args: PickMixin.stop_unconfirmed_closure(n,*args)
    target = np.eye(4)
    actual = target.copy()
    actual[0,3] = .008
    half = .03847 if closed else .05
    verify_platen_contact(n, target, actual, dict(left_gripper_joint1=half,left_gripper_joint2=half),
                          closed=closed)


def test_platen_uses_collision_padding_only_once(tmp_path):
    from grasp_pick import verify_platen_contact
    n = node(tmp_path)
    n.specimen_world = np.eye(4)
    n.pick_object = NS(primitives=[NS(dimensions=[.074, .081442911, .024])])
    n.stop_unconfirmed_closure = lambda *args: PickMixin.stop_unconfirmed_closure(n,*args)
    actual = np.eye(4)
    actual[1,3] = .00870868
    jaws = dict(left_gripper_joint1=.050012, left_gripper_joint2=.050012)
    verify_platen_contact(n, np.eye(4), actual, jaws, closed=False)


def test_platen_fit_uses_actual_points_not_padded_collision_box(tmp_path):
    from grasp_pick import verify_platen_contact, VerificationStopped
    n = node(tmp_path)
    n.specimen_world = np.eye(4)
    n.pick_object = NS(primitives=[NS(dimensions=[.07628, .07694, .02212])])
    n.stop_unconfirmed_closure = lambda *args: PickMixin.stop_unconfirmed_closure(n,*args)
    points = np.zeros((100,3))
    points[:,1] = np.linspace(-.03747, .03747, 100)
    n.fused = points, None, np.ones(100, dtype=bool)
    actual = np.eye(4)
    actual[1,3] = .01249
    jaws = dict(left_gripper_joint1=.05, left_gripper_joint2=.05)
    verify_platen_contact(n, np.eye(4), actual, jaws, closed=False)
    actual[1,3] += .001
    with pytest.raises(VerificationStopped, match='outside open jaw'):
        verify_platen_contact(n, np.eye(4), actual, jaws, closed=False)


def test_platen_width_ignores_flare_beyond_rotated_fingertips(tmp_path):
    from grasp_pick import verify_platen_contact, VerificationStopped
    n = node(tmp_path)
    n.specimen_world = np.eye(4)
    n.pick_object = NS(primitives=[NS(dimensions=[.08822, .07627, .02223])])
    n.stop_unconfirmed_closure = lambda *args: PickMixin.stop_unconfirmed_closure(n,*args)
    actual = np.eye(4)
    actual[:2,:2] = [[0., -1.], [1., 0.]]
    actual[:3,3] = [-.29, -.008, .1]
    jaws = dict(left_gripper_joint1=.05, left_gripper_joint2=.05)
    # At 14:21 the 54.48 mm flare was ahead of the tips, not in their stroke.
    local = np.array([[-.015, -.036, 0.], [-.015, .032, 0.], [.007, -.05448, 0.]])
    def check():
        n.fused = local @ actual[:3,:3].T + actual[:3,3], None, np.ones(3, dtype=bool)
        verify_platen_contact(n, actual, actual, jaws, closed=False)
    check()
    local[2,0] = -.007
    with pytest.raises(VerificationStopped, match='outside open jaw'):
        check()
    local[:,0] = .007
    with pytest.raises(VerificationStopped):
        check()


def test_platen_rejects_offset_and_false_contact(tmp_path):
    from grasp_pick import verify_platen_contact, VerificationStopped
    n=node(tmp_path)
    n.specimen_world=np.eye(4)
    n.pick_object=NS(primitives=[NS(dimensions=[.07455,.09069,.02389])])
    n.stop_unconfirmed_closure=lambda *args: PickMixin.stop_unconfirmed_closure(n,*args)
    target=np.eye(4)
    offset=target.copy()
    offset[:3,3]=[.00517,-.01182,.01419]
    def jaws(width):
        return dict(left_gripper_joint1=width/2,left_gripper_joint2=width/2)
    verify_platen_contact(n,target,target,jaws(.1),closed=False)
    verify_platen_contact(n,target,target,jaws(.089),closed=True)
    with pytest.raises(VerificationStopped,match="outside open jaw"):
        verify_platen_contact(n,target,offset,jaws(.1),closed=False)
    with pytest.raises(VerificationStopped,match="width"):
        verify_platen_contact(n,target,target,jaws(.01028),closed=True)
    with pytest.raises(VerificationStopped):
        verify_platen_contact(n,target,target,jaws(np.nan),closed=True)


def test_direct_platen_box_round_trip_preserves_support_and_size():
    from grasp_pick import platen_box_pose
    from grasp_place import matrix
    from scipy.spatial.transform import Rotation
    floor = .085
    height = .023252435602789945
    box = np.eye(4)
    box[:3,3] = [-.283744, .014068, floor+height/2]
    before = box.copy()
    tcp = np.eye(4)
    tcp[:3,:3] = Rotation.from_euler("zyx", [3.08,.262,.002]).as_matrix()
    tcp[:3,3] = [-.29821,.01498,.09662]
    recovered = tcp @ np.linalg.inv(tcp) @ matrix(platen_box_pose(box))
    assert np.array_equal(box, before)
    assert 0 < recovered[2,3] - height/2 - floor < 1e-13
    assert np.array_equal(recovered[:2,3].round(12),box[:2,3].round(12))


def test_platen_obstacle_keeps_returns_and_requires_observed_gap():
    from grasp_pick import platen_obstacle_bounds
    cloud = np.array([[-.004,-.004,.186],[.004,.004,.201]])
    cam = np.array([.15,0,.35])
    floor = np.stack(np.meshgrid(np.arange(-.18,.02,.0005), np.arange(-.02,.02,.0005), [.085]), -1).reshape(-1,3)
    def bounds(points):
        frame = dict(xyz=points-cam, world_camera=np.eye(4))
        frame['world_camera'][:3,3] = cam
        return platen_obstacle_bounds(cloud, .085, .109, frame)
    lo,hi = bounds(np.vstack([floor, cloud]))
    assert .16 < lo[2] <= .185 and hi[2] >= .202
    assert (cloud>=lo).all() and (cloud<=hi).all()
    for unavailable in (cloud, floor[floor[:,1] > 0], np.vstack([floor, [0.,0.,.132]])):
        assert bounds(unavailable)[0][2] == .085
    # A wider patch can occlude the highest slices only. Keep the unknown
    # portion, but don't turn it into a pillar through the specimen.
    upper = np.array([[-.015,-.005,.1725],[.005,.003,.195]])
    rays = (floor-cam)/(.085-cam[2])
    under = cam+rays*(.165-cam[2])
    occluded = (under[:,0]<-.014) & (under[:,1]<-.004)
    frame = dict(xyz=np.vstack([floor[~occluded],upper])-cam,world_camera=np.eye(4))
    frame['world_camera'][:3,3]=cam
    bottom=platen_obstacle_bounds(upper,.085,.109,frame)[0][2]
    assert .109 < bottom < .165


def test_platen_obstacle_keeps_occlusion_and_padding_without_filling_seen_corner(tmp_path):
    from moveit_msgs.msg import PlanningScene
    n = platen_node_with_points(tmp_path)
    n.pick_scene = None
    n.pick_service = lambda client, req: NS(scene=PlanningScene())
    center = np.array([n.region.x, n.region.y, 0.])
    x = np.linspace(-.006, .006, 13)
    cloud = np.array([[u, v, .180 + u] for u in x for v in x]) + center
    n.platen_obstacles = [cloud]
    eye = center + [.15, 0., .35]
    floor = np.stack(np.meshgrid(np.arange(-.16, .02, .0005),
                                 np.arange(-.02, .02, .0005), [.085]), -1).reshape(-1, 3) + center
    frame = dict(xyz=np.vstack([floor, cloud])-eye, world_camera=np.eye(4))
    frame['world_camera'][:3, 3] = eye
    n.capture_frames = [frame]

    def occupied():
        _, obj = PickMixin.pick_world_object(n, apply=False).world.collision_objects
        assert obj.id == 'utm_platen_other_returns'
        half = np.array([p.dimensions for p in obj.primitives]) / 2
        centers = np.array([[p.position.x,p.position.y,p.position.z] for p in obj.primitive_poses])
        return lambda point: np.any(np.all(np.abs(point-centers) <= half+1e-10, axis=1))

    inside = occupied()
    for point in cloud:
        for offset in ((-.001, .001, -.006), (.001, -.001, .001), (0, 0, 0)):
            assert inside(point + offset)
    corner = center + [.005, 0., .170]
    assert not inside(corner)
    frame['xyz'] = cloud-eye
    blocked = occupied()
    assert blocked(corner) and blocked(center + [.005, 0., .086])


def test_near_floor_return_keeps_solid_base_even_when_floor_is_visible():
    from grasp_pick import platen_obstacle_bounds, platen_obstacle_boxes
    x = np.linspace(-.006, .006, 13)
    cloud = np.array([[u, v, .090 + (u+.006)*2] for u in x for v in x])
    eye = np.array([.15, 0., .35])
    # A small depth bias below the registered platen cannot establish a gap.
    floor = np.stack(np.meshgrid(np.arange(-.08, .02, .0005),
                                  np.arange(-.02, .02, .0005), [.082]), -1).reshape(-1, 3)
    frame = dict(xyz=np.vstack([floor, cloud])-eye, world_camera=np.eye(4))
    frame['world_camera'][:3,3] = eye
    lo,hi = platen_obstacle_bounds(cloud, .085, .109, frame)
    boxes = platen_obstacle_boxes(cloud, lo, hi, frame, floor=.085)
    assert all(a[2] == .085 for a,b in boxes)


def test_obstacle_blocks_swept_payload_before_close():
    from grasp_pick import platen_lift_clear
    box=np.eye(4)
    box[2,3]=.097
    dims=np.array([.075,.091,.024])
    assert not platen_lift_clear(box,dims,[([-.01,-.01,.085],[.01,.01,.20])])
    assert not platen_lift_clear(box,dims,[([-.01,-.01,.14],[.01,.01,.20])])
    assert platen_lift_clear(box,dims,[([-.01,-.01,.18],[.01,.01,.20])])
    assert platen_lift_clear(box,dims,[([.06,-.01,.085],[.07,.01,.20])])


def test_rotated_lift_checks_the_actual_corner_and_full_sweep():
    from grasp_pick import platen_lift_clear
    box = np.eye(4)
    box[:2,:2] = np.array([[1.,-1.],[1.,1.]]) / np.sqrt(2.)
    box[2,3] = .10
    dims = np.array([.080,.040,.030])
    # In the world bounding box, but outside the narrow diagonal of the part.
    outside = ([.030,-.036,.09],[.036,-.030,.11])
    assert platen_lift_clear(box,dims,[outside])
    # Overlap only halfway up the lift. One clear patch cannot clear both.
    inside = ([.014,-.018,.124],[.018,-.014,.126])
    assert not platen_lift_clear(box,dims,[outside,inside])
    # The touching endpoint is not a free path.
    assert not platen_lift_clear(box,dims,[([0.,0.,.165],[.008,.008,.18])])


def test_platen_requires_one_grasp_supported_body():
    from grasp_search import platen_body
    points = np.stack(np.meshgrid(np.arange(20), np.arange(20), [0]), -1).reshape(-1, 3)*.001
    returns = np.vstack([points, points[:10] + [0, 0, .08]])
    selected = platen_body(returns, [[.01, .01, .005]])
    assert selected.sum() == len(points) and not selected[-1]
    small=points[:60]+[.06, 0., 0.]
    keep=platen_body(np.vstack([points,points+[.018,0,0],small]), [[.01,.01,.005]])
    assert keep.sum()==800
    with pytest.raises(ValueError):
        platen_body(np.vstack([points,points+[.018,0,0],small]), [[.01,.01,.005],[.06,0,.005]])
    with pytest.raises(ValueError):
        platen_body(returns, [[.04, .04, .005]])
    with pytest.raises(ValueError):
        platen_body(np.vstack([points, points+[.05, 0, 0]]), [[.01, .01, .005]])


@pytest.mark.parametrize("case,removed", [
    ("glare", True), ("flat_white_part", False), ("unsaturated", False),
    ("no_holes", False), ("no_plate", False), ("target", False), ("large", False),
])
def test_platen_glare_is_not_a_solid_obstacle_but_preserves_contacts_and_other_bodies(tmp_path, case, removed):
    n = node(tmp_path)
    events = []
    n.log = lambda event, **data: events.append(event)
    y, x = np.indices((96, 128))
    xyz = np.stack([-.285+(x-64)*.001, .01+(y-48)*.001, np.full(x.shape,.085)],axis=-1)
    # Main body, disconnected stereo artifact, and a small real obstacle.
    main = (x>=34)&(x<94)&(y>=46)&(y<84)
    spot = (x>=57)&(x<(77 if case=="large" else 65))&(y>=20)&(y<28)
    part = (x>=90)&(x<98)&(y>=20)&(y<28)
    xyz[main,2] += .024
    xyz[part,2] += .012
    xyz[spot,2] += .010 if case=="flat_white_part" else .008 + .0016*((x[spot]+y[spot])%2)
    color = np.full(xyz.shape, 130, np.uint8)
    color[main] = [200, 30, 30]
    color[part] = 255
    color[(x>=40)&(x<83)&(y<42)] = 255
    if case=="unsaturated": color[spot] = 145
    valid = np.ones(x.shape, bool)
    if case!="no_holes": valid[16:32,53:69] = False
    if case=="no_plate": valid[:43,:85] = False
    valid[spot] = True
    np.savez(tmp_path/"rgbd.npz", mask=valid, xyz=xyz, color=color)
    rgbd = main.copy()
    if case=="target": rgbd[spot] = True
    n.capture_frames = [dict(source=str(tmp_path), xyz=xyz[valid], color=color[valid], target=rgbd[valid])]
    g = np.zeros((1,17))
    g[0,1:4] = [.04,.02,.01]
    g[0,4:13] = np.eye(3).ravel()
    g[0,13:16] = xyz[60,60]
    meta = dict(world_camera=np.eye(4).tolist(), table_registration=dict(method="surface_plane_rigid_v1"))
    kept, _ = grasp_search.register_platen_grasps(n,tmp_path,{},g,registered=meta)
    np.testing.assert_array_equal(kept,g)
    np.testing.assert_array_equal(n.capture_frames[0]["target"],main[valid])
    assert len(n.platen_obstacles)==(1 if removed else 2)
    assert any(np.array_equal(obj,xyz[part]) for obj in n.platen_obstacles)
    assert ("PLATEN_GLARE_FILTERED" in events)==removed


@pytest.mark.parametrize("case,removed", [
    ("silver_ramp", True), ("mirrored_ramp", True), ("flat", False),
    ("no_dropouts", False), ("depth_step", False), ("colour_edge", False),
    ("target_bridge", False), ("target_body", False), ("other_surface", False),
    ("unconfirmed_high_return", False), ("measured_underneath", True),
    ("single_root", False),
])
def test_platen_silver_streak_requires_continuous_measured_metal(tmp_path, case, removed):
    n = node(tmp_path)
    if case == "other_surface":
        n.region = Region(-.285, .01, size=.148, circle=True, surface="scale_pan", z=.085)
    y, x = np.indices((52, 64))
    if case == "mirrored_ramp":
        x = 63 - x
        n.side = "right"
    xyz = np.stack([-.285+(x-32)*.001, .01+(y-26)*.001, np.full(x.shape,.085)],axis=-1)
    spot = (x>=30)&(x<40)&(y>=21)&(y<31)
    bridge = (x>=26)&(x<30)&(y>=21)&(y<31)
    xyz[bridge,2] += .0015*(x[bridge]-26) + .001
    xyz[spot,2] += .0065 + .0025*((x[spot]+y[spot])%2)
    valid = (x<30) | spot
    color = np.full(xyz.shape, [173,190,183], np.uint8)
    target = np.zeros_like(valid)
    if case == "flat": xyz[spot,2] = .0915
    if case == "no_dropouts": valid[:] = True
    if case == "depth_step": xyz[bridge,2] = .085
    if case == "colour_edge": color[spot] = [140,140,140]
    if case == "target_bridge": target[bridge] = True
    if case == "target_body": target[21,31] = True
    if case == "single_root":
        valid[(x==27)&(y!=25)] = False
    if case in ("unconfirmed_high_return", "measured_underneath"):
        high = spot & (x>=36)
        xyz[high,2] += .010
        if case == "measured_underneath":
            # A second set of rays sees bare metal at the raised points' XY.
            xyz[high,0] -= .016
    ids = np.flatnonzero(spot[valid])
    body = xyz[spot]
    n.platen_obstacles = [body]
    grasp_search.filter_platen_glare(n, xyz[valid], valid, color, target[valid], [ids])
    assert len(n.platen_obstacles) == (0 if removed else 1)
    if not removed:
        np.testing.assert_array_equal(n.platen_obstacles[0], body)


def test_platen_drops_only_ambiguous_contact_and_preserves_obstacle(tmp_path, monkeypatch):
    n = node(tmp_path)
    sensor = tmp_path/'view-0'
    sensor.mkdir()
    center = np.array([n.region.x, n.region.y, n.region.z+.018])
    main = np.stack(np.meshgrid(np.arange(30), np.arange(30), [0]), -1).reshape(-1,3)*.001
    other = main[:60] + [0., .060, 0.]
    xyz = np.vstack([main,other]) + center
    mask = np.ones(len(xyz),bool)
    color = np.zeros_like(xyz, dtype=np.uint8)
    np.savez(sensor/'rgbd.npz', xyz=xyz, color=color, mask=mask)
    n.capture_frames = [dict(source=str(sensor), meta={}, xyz=xyz, color=color)]
    monkeypatch.setattr(grasp_search, 'register_capture', lambda *a, **kw:
                        dict(world_camera=np.eye(4).tolist(),table_registration=dict(method='fixture')))
    def grasp(y, width=.025):
        g = np.zeros(17)
        g[1:4] = [width,.02,.01]
        g[4:13] = np.eye(3).ravel()
        g[13:16] = center + [.005,y,0.]
        return g
    # A discarded wide row must not shift the indices of the usable contacts.
    rows = np.stack([grasp(.010,.10),grasp(.044),grasp(.006),grasp(.020)])
    kept,_ = grasp_search.register_platen_grasps(n,tmp_path,{},rows)
    np.testing.assert_array_equal(kept,rows[2:])
    np.testing.assert_allclose(n.platen_obstacles,[other+center])
    assert not np.load(sensor/'target-mask.npy')[len(main):].any()
    with pytest.raises(ValueError):
        grasp_search.register_platen_grasps(n,tmp_path,{},rows[1:2])
    with pytest.raises(ValueError):
        grasp_search.register_platen_grasps(n,tmp_path,{},np.stack([grasp(.006),grasp(.060)]))


def test_platen_uses_measured_jaw_opening_and_original_grasp_index(tmp_path):
    from grasp_pick import pick_options
    n=node(tmp_path)
    n.direct_platen_pick=True
    n.specimen_world=np.eye(4)
    n.specimen_world[:3,3]=[n.region.x,n.region.y,n.region.z+.013]
    n.pick_object=NS(primitives=[NS(dimensions=[.089,.076,.026])])
    g=np.zeros(17)
    g[1]=.07
    t=n.specimen_world.copy()
    n.candidates=[(g,t,t,{})]
    n.pick_open_fingers={'left_gripper_joint1':.05,'left_gripper_joint2':.05}
    choices=list(pick_options(n))
    assert len(choices) <= 8
    assert len({t.tobytes() for _,_,t,_ in choices}) == len(choices)
    assert choices and all(i==0 and row is g and n.region.approach_clear(target,pre)
                           for i,row,target,pre in choices)
    # Short crushed parts should not force a full 24 mm fingertip offset.
    first = choices[0][2]
    assert -(np.linalg.inv(first) @ n.specimen_world)[0,3] == pytest.approx(.014)
    assert choices[0][3][:3,3] == pytest.approx(first[:3,3] - .08*first[:3,0])
    n.platen_bounds = [(np.array([-.26,0.,.170]), np.array([-.25,.01,.19]))]
    alternatives = list(pick_options(n))
    # A shallower bite and steeper entry can clear the overhead returns.
    assert any(t[2,0] < -.30 and .008 < -(np.linalg.inv(t) @ n.specimen_world)[0,3] < .010
               for _,_,t,_ in alternatives)
    n.pick_open_fingers['left_gripper_joint2']=.009
    assert not list(pick_options(n))


def test_direct_rejects_blocked_straight_approach_before_global_plan(tmp_path):
    n=node(tmp_path)
    n.direct_platen_pick=True
    n.specimen_world=np.eye(4)
    n.specimen_world[:3,3]=[n.region.x,n.region.y,n.region.z+.014]
    n.pick_object=NS(primitives=[NS(dimensions=[.08,.06,.028])])
    n.candidates=[([.9,.07],n.specimen_world,np.eye(4),{})]
    n.state=lambda ready: ({},{})
    n.settle=lambda other: None
    n.capture=lambda i: None
    n.pick_world_object=lambda **kwargs: None
    n.pick_check=lambda: ({},dict(left_gripper_joint1=.05,left_gripper_joint2=.05))
    n.pick_candidate_reachable=lambda *args: True
    n.pick_pregrasp_state=lambda *args: object()
    n.pick_open_state=lambda state: state
    def blocked(state,target):
        raise RuntimeError('blocked')
    n.pick_cartesian=blocked
    n.preview_one=lambda pre: pytest.fail('global plan before straight approach screen')
    with pytest.raises(RuntimeError,match='No candidate'):
        PickMixin._single_pick(n,plan_only=True)
