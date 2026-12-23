"""One pick cannot close on a missed approach or lift on an unverified contact."""
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

import graspnet_mtc_pick as pick


def fixture(monkeypatch, tmp_path):
    target = np.eye(4)
    ref = {"right_joint1": .2, "left_joint1": .1}
    meta = dict(time=time.time(), world_camera=target, joints=ref)
    np.savez(tmp_path/"rgbd.npz", color=np.zeros((1, 1, 3)), xyz=np.zeros((1, 1, 3)))
    node = Mock(side="right", route_lease_token=None, a=NS(grasp_backend="graspnet"), capture_frames=[dict(meta=meta)],
                candidates=[([1., .035, 0., .03], target, target, ref)], model=None)
    monkeypatch.setattr(pick,"observation_plan",lambda node: "observe")
    node.assert_scan_empty = Mock()
    node.state.return_value = node.pick_check.return_value = ({}, ref)
    node.capture.return_value = tmp_path
    node.pick_gripper.return_value = True
    monkeypatch.setattr(pick, "detect_specimen", lambda *a, **kw: dict(mask=np.ones(1, bool)))
    fk = Mock(return_value={"right_tcp": target, "right_base_link": np.eye(4)})
    monkeypatch.setattr(pick, "fk", fk)
    planner = Mock(return_value=(0, ["pre","approach","lift"]))
    monkeypatch.setattr(pick, "plan_segments", planner)
    return node, planner, fk


def test_preview_does_not_move_or_close(monkeypatch,tmp_path):
    node,_,_ = fixture(monkeypatch,tmp_path)
    pick.run_pick(node,preview=True)
    node.pick_gripper.assert_not_called()
    node.pick_run_trajectory.assert_not_called()
    node.pick_attach_object.assert_not_called()
    assert node.phase == "PICK_PLANNED"


def test_planning_failure_leaves_robot_and_scene_untouched(monkeypatch,tmp_path):
    node,planner,_=fixture(monkeypatch,tmp_path)
    planner.side_effect=RuntimeError("no path")
    with pytest.raises(RuntimeError,match="no path"):
        pick.run_pick(node,preview=False)
    node.pick_world_object.assert_called_once_with(apply=False)
    node.pick_run_trajectory.assert_not_called()
    node.pick_gripper.assert_not_called()


def test_missing_contact_stops_before_attachment_or_lift(monkeypatch,tmp_path):
    node,planner,_ = fixture(monkeypatch,tmp_path)
    node.pick_gripper.side_effect = [True,False]
    with pytest.raises(RuntimeError,match="contact"):
        pick.run_pick(node,preview=False)
    assert planner.call_count == 1
    node.pick_attach_object.assert_not_called()
    assert [c.args[0] for c in node.pick_run_trajectory.call_args_list] == ["pre","approach"]


def test_table_scan_plans_both_legs_then_infers_at_home(monkeypatch,tmp_path):
    from rebot_vr_mock.grasp_search import Region
    node,planner,_ = fixture(monkeypatch,tmp_path)
    node.region = Region(.2,0,0,.15)
    node.a.output = tmp_path
    (tmp_path/"tracking.enabled").touch()
    joints = {f"right_joint{i}":0. for i in range(1,7)}
    node.state.return_value = node.pick_check.return_value = ({},joints)
    node.capture_frames[0]["meta"]["joints"] = joints
    overhead = dict(world_center=[.2,0,.04],time=time.time(),optical_center=[0.,0.,1.1])
    node.tcp_camera = np.eye(4)
    target = np.eye(4)
    target[:3,:3] = Rotation.from_euler('y',45,degrees=True).as_matrix()
    node.candidates = [([1.,.05],target,target,joints)]
    node.specimen_world = np.eye(4)
    node.pick_object.primitives = [NS(dimensions=[.05]*3)]
    monkeypatch.setattr(pick,"confirm_full_open",Mock())
    monkeypatch.setattr(pick,"open_jaw_aperture",Mock(return_value=(-.034,.034,-.010)))
    monkeypatch.setattr(pick,"fits_open_jaws",Mock(return_value=True))
    node.fused = (None,None,np.ones(50,bool))
    monkeypatch.setattr(pick,"capture_table",Mock(return_value=overhead))
    planner.side_effect = [(0,["outbound","home"]),RuntimeError("no wrist grasp path")]
    with pytest.raises(RuntimeError,match="no wrist grasp path"):
        pick.run_pick(node,preview=False)
    assert planner.call_args_list[0].kwargs["return_home"]
    calls=[(c[0],c.args) for c in node.mock_calls]
    assert calls.index(("pick_run_trajectory",("outbound",))) < calls.index(("capture",(0,)))
    assert calls.index(("capture",(0,))) < calls.index(("pick_run_trajectory",("home",)))
    assert calls.index(("pick_run_trajectory",("home",))) < calls.index(("infer_fused",()))
    node.pick_gripper.assert_called_once_with(True)
    assert calls.index(("pick_gripper",(True,))) < calls.index(("pick_run_trajectory",("outbound",)))


def test_wrong_tcp_stops_before_close(monkeypatch,tmp_path):
    node,_,fk = fixture(monkeypatch,tmp_path)
    measured=np.eye(4)
    measured[2,3]=.025
    fk.return_value={"right_tcp":measured}
    with pytest.raises(RuntimeError,match="TCP"):
        pick.run_pick(node,preview=False)
    node.pick_gripper.assert_called_once_with(True)
    node.pick_attach_object.assert_not_called()


def test_preplanned_lift_revalidated_after_contact_and_verified(monkeypatch,tmp_path):
    node,planner,_=fixture(monkeypatch,tmp_path)
    node.pick_object.primitives=[NS(dimensions=[.025]*3)]
    pick.run_pick(node,preview=False)
    assert [c.args[0] for c in node.pick_run_trajectory.call_args_list]==["pre","approach","lift"]
    assert [c.args[1] for c in planner.call_args_list] == ["approach","validate_lift"]
    assert planner.call_args_list[0].kwargs["preview_object"] is not None
    assert planner.call_args.kwargs["trajectory_to_check"] == "lift"
    names=[c[0] for c in node.mock_calls]
    assert names.index("pick_attach_object") < max(i for i,n in enumerate(names) if n=="pick_run_trajectory") < names.index("verify_lift")
    assert node.phase=="PICK_DONE"


def test_expired_capture_cannot_open_gripper(monkeypatch,tmp_path):
    node,_,_=fixture(monkeypatch,tmp_path)
    node.capture_frames[0]["meta"]["time"]-=125
    with pytest.raises(RuntimeError,match="expired"):
        pick.run_pick(node,preview=False)
    node.pick_gripper.assert_not_called()


def test_observation_goals_aim_the_mounted_camera_at_table_center():
    from scipy.spatial.transform import Rotation
    from rebot_vr_mock.grasp_search import Region
    region = Region(.45, 0., 0., .30)
    mount = np.eye(4)
    mount[:3, :3] = Rotation.from_euler("x", 45, degrees=True).as_matrix()
    mount[:3, 3] = [.02, -.03, .04]
    views = pick.observation_goals(region, mount)
    assert 1 <= len(views) <= 32
    for view in views:
        tcp = np.eye(4)
        tcp[:3, :3] = Rotation.from_quat(view["target"]["orientation"]).as_matrix()
        tcp[:3, 3] = view["target"]["position"]
        camera = tcp @ mount
        aim = np.array([region.x, region.y, .035]) - camera[:3, 3]
        np.testing.assert_allclose(camera[:3, 2], aim / np.linalg.norm(aim), atol=1e-10)


@pytest.mark.parametrize("side", ["left", "right"])
def test_printer_plan_requires_its_own_bed_at_selected_height(side):
    from moveit_msgs.msg import CollisionObject, PlanningScene
    from geometry_msgs.msg import Pose, Point
    from shape_msgs.msg import Mesh, MeshTriangle
    from grasp_search_surfaces import BED_CENTER_Y, BED_ZERO_MM

    local_top = (BED_ZERO_MM - 260.) / 1000.
    region = NS(surface="printer_" + side, x=.6, y=.12+BED_CENTER_Y, z=.30+local_top, yaw=0.)
    scene = PlanningScene()
    bed = CollisionObject(id=f"ax4lab_printer_{side}_bed_z")
    bed.header.frame_id = 'world'
    bed.pose.position = Point(x=.6, y=.12, z=.30)
    bed.pose.orientation.w = 1.
    bed.meshes = [Mesh(vertices=[Point(x=x, y=y, z=local_top) for x,y in [(0.,0.),(.12,.12),(.12,-.12)]],
                       triangles=[MeshTriangle(vertex_indices=[0,1,2])])]
    origin = Pose(); origin.orientation.w = 1.
    bed.mesh_poses = [origin]
    fixed = CollisionObject(id=f"ax4lab_printer_{side}_fixed")
    scene.world.collision_objects = [fixed, bed]
    pick.validate_support_scene(scene, region)
    bed.pose.position.z += .015
    with pytest.raises(RuntimeError, match="bed|surface"):
        pick.validate_support_scene(scene, region)
    bed.id = 'ax4lab_printer_' + ('left' if side == 'right' else 'right') + '_bed_z'
    with pytest.raises(RuntimeError, match="bed|surface"):
        pick.validate_support_scene(scene, region)


def test_scale_plan_checks_cylinder_top_in_world_and_radius():
    from geometry_msgs.msg import Point, Pose
    from shape_msgs.msg import SolidPrimitive
    from moveit_msgs.msg import CollisionObject, PlanningScene
    scene = PlanningScene()
    pan = CollisionObject(id="cas_scale_pan")
    pan.header.frame_id = 'world'
    pan.pose.position = Point(x=.55, y=-.05, z=.18)
    pan.pose.orientation.w = 1.
    part = Pose(); part.position.z=.08; part.orientation.w=1.
    pan.primitive_poses = [part]
    pan.primitives = [SolidPrimitive(type=SolidPrimitive.CYLINDER, dimensions=[.006,.065])]
    scene.world.collision_objects = [pan, CollisionObject(id="cas_scale_body")]
    region = NS(surface="scale_pan", x=.55, y=-.05, z=.263, size=.13, depth=.13)
    pick.validate_support_scene(scene, region)
    region.z = .233
    with pytest.raises(RuntimeError, match="pan|surface"):
        pick.validate_support_scene(scene, region)
    region.z = .263
    pan.primitives[0].dimensions[1] = .03
    with pytest.raises(RuntimeError, match="pan|surface"):
        pick.validate_support_scene(scene, region)


def test_utm_scene_checks_lower_platen_and_crosshead_after_move():
    from geometry_msgs.msg import Point, Pose
    from moveit_msgs.msg import CollisionObject, PlanningScene
    from shape_msgs.msg import Mesh
    scene = PlanningScene()
    region = NS(surface="utm_platen", x=-.285, y=.01, z=.08, size=.148, depth=.148, ceiling=.065)
    def platen(name, z, face_radius):
        obj = CollisionObject(id=name)
        obj.header.frame_id = 'world'
        origin = Pose(); origin.orientation.w = 1.
        xy = [(0., 0.), (-face_radius, 0.), (face_radius, 0.),
              (0., -face_radius), (0., face_radius)]
        obj.meshes = [Mesh(vertices=[Point(x=region.x+x, y=region.y+y, z=z) for x,y in xy])]
        obj.mesh_poses = [origin]
        return obj
    # The recorded mesh has a 0.8 mm chamfer on each platen rim.
    lower = platen('qm100t_fixed', region.z, .0732)
    upper = platen('qm100t_crosshead', region.z+.03, .0742)
    upper.pose.position.z = .035
    scene.world.collision_objects = [lower,upper]
    pick.validate_support_scene(scene, region)
    upper.pose.position.z += .02
    with pytest.raises(RuntimeError, match="platen|surface"):
        pick.validate_support_scene(scene, region)
    # A crosshead containing a copy of the lower disk is the wrong part,
    # even when its underside is at the expected height.
    wrong_upper = platen('qm100t_crosshead', region.z + region.ceiling, .0732)
    scene.world.collision_objects = [lower, wrong_upper]
    with pytest.raises(RuntimeError, match='crosshead platen footprint'):
        pick.validate_support_scene(scene, region)


def test_table_candidates_favor_approach_from_selected_arm():
    toward = np.eye(4)
    toward[:3, :3] = Rotation.from_euler('y', 62, degrees=True).as_matrix()
    toward[:3, 3] = [.3, 0., .03]
    away = toward.copy()
    away[:3, :3] = Rotation.from_euler('z', 180, degrees=True).as_matrix() @ toward[:3, :3]
    rows = [(np.array([.70, .05]), pose, pose, {}) for pose in (away, toward)]
    assert pick.table_pick_order(rows, np.array([0., 0., .2])) == [1, 0]


@pytest.mark.parametrize("center", [[.020, 0, 1.], [0, 0, float('nan')]])
def test_changed_or_missing_fixed_camera_observation_blocks_pick(center):
    from grasp_overhead import check_stationary
    before = {"optical_center": [0., 0., 1.]}
    with pytest.raises(RuntimeError):
        check_stationary(before, {"optical_center": center})


def test_open_jaws_must_clear_the_approached_part_of_the_box():
    from grasp_overhead import fits_open_jaws
    aperture = (-.033, .033, -.009)
    cube = np.eye(4)
    cube[0, 3] = .004
    assert fits_open_jaws(cube, [.05]*3, np.eye(4), aperture)
    cube[1, 3] = .014
    assert not fits_open_jaws(cube, [.05]*3, np.eye(4), aperture)
    cube[1, 3] = 0
    cube[:3, :3] = Rotation.from_euler('x', 45, degrees=True).as_matrix()
    assert not fits_open_jaws(cube, [.05]*3, np.eye(4), aperture)



def test_table_grasp_rejects_tilt_and_misaligned_side_faces():
    specimen = np.eye(4)
    specimen[:3,:3] = Rotation.from_euler('z',27,degrees=True).as_matrix()
    good = np.eye(4)
    good[:3,:3] = specimen[:3,:3] @ Rotation.from_euler('y',45,degrees=True).as_matrix()
    assert pick.level_grasp(good, specimen)
    rolled = good.copy()
    rolled[:3,:3] = good[:3,:3] @ Rotation.from_euler('z',7,degrees=True).as_matrix()
    assert not pick.level_grasp(rolled, specimen)
    face_mismatch = good.copy()
    face_mismatch[:3,:3] = Rotation.from_euler('z',13,degrees=True).as_matrix() @ good[:3,:3]
    assert not pick.level_grasp(face_mismatch, specimen)
    for pitch in (32, 58, 72, 90):
        diagonal = good.copy()
        diagonal[:3, :3] = specimen[:3, :3] @ Rotation.from_euler('y',pitch,degrees=True).as_matrix()
        assert not pick.level_grasp(diagonal, specimen)


def test_table_prefers_45_degrees_but_keeps_original_orientation_and_axis():
    specimen = np.eye(4)
    specimen[:3, :3] = Rotation.from_euler('z', 27, degrees=True).as_matrix()
    target = np.eye(4)
    target[:3, :3] = specimen[:3, :3] @ Rotation.from_euler('y', 72, degrees=True).as_matrix()
    target[:3, 3] = [.22, .05, .026]
    misleading_pregrasp = target.copy()
    misleading_pregrasp[:3, 3] += [0., .04, .04]
    rows = [(np.array([.8, .05]), target, misleading_pregrasp, {})]
    choices, selected = pick.grasp_choices(rows, specimen)
    assert len(choices) == 12
    for i, choice in enumerate(choices):
        _, grasp, _, gap = selected[choice['index']]
        np.testing.assert_allclose(grasp[:3, 3], target[:3, 3])
        assert abs(grasp[:3, 1] @ target[:3, 1]) == pytest.approx(1.)
        pitch, _, _ = pick.level_grasp_angles(grasp, specimen)
        assert pitch == pytest.approx(45. if i < 6 else pick.level_grasp_angles(target, specimen)[0])
        if i >= 6:
            np.testing.assert_allclose(grasp[:3, 0], target[:3, 0])
        pre = np.array(choice['pregrasp']['position'])
        np.testing.assert_allclose(grasp[:3, 3] - pre, gap * grasp[:3, 0])
        np.testing.assert_allclose(choice['pregrasp']['orientation'], choice['grasp']['orientation'])


def test_table_trajectory_rejects_diagonal_motion_across_the_jaws(monkeypatch):
    target = np.eye(4)
    target[:3, :3] = Rotation.from_euler('y', 45, degrees=True).as_matrix()
    node = NS(model=None, side='right', specimen_world=np.eye(4))
    path = NS(joint_trajectory=NS(joint_names=['point'], points=[NS(positions=[i]) for i in range(3)]))

    def planned_pose(_, joints):
        pose = target.copy()
        pose[:3, 3] = float(joints['point']) * direction
        return {'right_tcp': pose}

    monkeypatch.setattr(pick, 'fk', planned_pose)
    direction = np.array([0., .020, -.020])
    with pytest.raises(RuntimeError, match='insertion axis'):
        pick.verify_grasp_path(node, {}, path, specimen=node.specimen_world, insertion_axis=target[:3, 0])
    direction = .02 * target[:3, 0]
    pick.verify_grasp_path(node, {}, path, specimen=node.specimen_world, insertion_axis=target[:3, 0])
    target[:3, :3] = Rotation.from_euler('y', 70., degrees=True).as_matrix()
    direction = .02 * target[:3, 0]
    pick.verify_grasp_path(node, {}, path, insertion_axis=target[:3, 0])


def test_table_diagonal_enters_from_the_selected_arm_side():
    target = np.eye(4)
    target[:3, :3] = Rotation.from_euler('ZY', [180, 65], degrees=True).as_matrix()
    target[:3, 3] = [.24, .02, .02]
    base = np.array([0., .01, .06])

    grasp = pick.table_diagonal_grasp(target, np.eye(4), base)

    assert grasp[0, 0] > .70
    assert grasp[2, 0] < -.70
    np.testing.assert_allclose(grasp[:3, 1], target[:3, 1], atol=1e-12)
    np.testing.assert_allclose(grasp[:3, 3], target[:3, 3])


def test_overhead_inference_retains_parallel_candidates_for_both_arms(tmp_path):
    import threading
    from rebot_vr_mock.grasp_search import Region

    pytest.importorskip("cv2")
    color = np.zeros((8, 8, 3), dtype=np.uint8)
    color[..., 0] = 255
    xyz = np.broadcast_to([.25, 0., .035], color.shape)
    valid = np.ones(color.shape[:2], dtype=bool)

    class Exposure(threading.Event):
        def wait(self, timeout=None):
            token = (tmp_path / "overhead-frame.request").read_text()
            np.savez(tmp_path / f"overhead-{token}.npz", timestamp=time.time(),
                     serial="262522301213", color=color, xyz=xyz, mask=valid, world_camera=np.eye(4))
            return False

    def infer(argv, _timeout):
        capture = tmp_path / "overhead"
        rows = []
        rolls = (5, 0) if "--sample-tilts" in argv else (5,)
        for roll in rolls:
            rotation = Rotation.from_euler("YX", [45, roll], degrees=True).as_matrix()
            rows.append([1., .05, .02, .01, *rotation.ravel(), .25, 0., .035, -1])
        np.save(capture / "grasps.npy", rows)

    node = NS(a=NS(output=tmp_path, runtime=tmp_path), run_dir=tmp_path,
              region=Region(.25, 0., 0., .3, surface="table"),
              publish_lock=threading.Lock(), stop_event=Exposure(), subprocess=infer)
    pick.capture_table(node, {})
    for base_y in (-.26, .26):
        choices, _ = pick.grasp_choices(node.candidates, np.eye(4), base=np.array([0., base_y, 0.]))
        assert choices


def test_unreachable_early_grasps_do_not_consume_printer_candidate_budget():
    from rebot_vr_mock.grasp_search import Region
    rows = []
    for i in range(40):
        target = np.eye(4)
        target[:3, 3] = [.20 + i * .001, 0., .05]
        rows.append(([1., .05], target, target, {}))
    choices, selected = pick.grasp_choices(
        rows, source=Region(.25, 0., 0., .256, surface='printer_right'),
        reachable=lambda target: target[0, 3] >= .22)
    assert {selected[c['index']][0] for c in choices} == set(range(20, 40))
    assert selected[choices[0]['index']][0] == 20
    assert all(selected[c['index']][0] >= 20 for c in choices)


def test_complete_route_failure_tries_alternative_grasps_without_restarting_motion():
    preferred, alternative = ([{'index':0}], {0:'preferred'}), ([{'index':1}], {1:'raw'})
    calls=[]
    def solve(pool):
        calls.append(pool)
        if pool is preferred[0]:
            raise RuntimeError('MTC planning failed: No solution')
        return 'complete route'
    result, used = pick.plan_grasp_preferences(solve, preferred, lambda: alternative)
    assert result == 'complete route' and used is alternative
    assert calls == [preferred[0], alternative[0]]


def test_cancellation_and_planner_transport_errors_do_not_trigger_alternatives():
    alternative=Mock()
    for reason in ['Transfer canceled', 'Native pick planner exited', 'Wrist capture expired']:
        with pytest.raises(RuntimeError, match=reason):
            pick.plan_grasp_preferences(Mock(side_effect=RuntimeError(reason)), ([], {}), alternative)
    alternative.assert_not_called()
