"""Plan-only replay of a left UTM pickup. No ROS graph, camera or motor owner."""
from types import SimpleNamespace as NS
from threading import Event
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from moveit_msgs.msg import (AttachedCollisionObject, CollisionObject, PlanningScene,
                             RobotState, RobotTrajectory)
from sensor_msgs.msg import JointState
from shape_msgs.msg import SolidPrimitive
from trajectory_msgs.msg import JointTrajectoryPoint

import grasp_pick
import graspnet_mtc_pick
import home_motion
from grasp_place import PlaceMixin
from moveit_motion import pose
from rebot_vr_mock.grasp_search import Region


def path(start, end):
    result = RobotTrajectory()
    result.joint_trajectory.joint_names = [f'left_joint{i}' for i in range(1, 7)]
    result.joint_trajectory.points = [
        JointTrajectoryPoint(positions=[v] * 6) for v in (start, end)]
    result.joint_trajectory.points[-1].time_from_start.sec = 1
    return result


class Trial(grasp_pick.PickMixin, PlaceMixin):
    side = 'left'
    a = NS(grasp_backend='graspnet')
    region = Region(-.285, .01, size=.148, circle=True, surface='utm_platen',
                    z=.085, depth=.148, ceiling=.367)

    def __init__(self):
        self.stop_event = Event()
        self.model = ET.fromstring("""
            <robot><joint type="fixed"><parent link="world"/><child link="left_tcp"/>
              <origin xyz="-.29949 .01 .097" rpy="0 .261799 3.141593"/>
            </joint></robot>""")
        self.specimen_world = np.eye(4)
        self.specimen_world[:3, 3] = [-.285, .01, .097]
        self.pick_object = CollisionObject(id='grasp_search_specimen')
        self.pick_object.header.frame_id = 'world'
        self.pick_object.primitives = [SolidPrimitive(type=1, dimensions=[.074, .090, .024])]
        self.pick_object.primitive_poses = [pose(self.specimen_world)]
        self.snapshot = PlanningScene()
        self.snapshot.world.collision_objects = [
            self.pick_object, CollisionObject(id='utm_platen_other_returns')]
        self.q = {f'left_joint{i}': .1 for i in range(1, 7)}
        self.q.update(left_gripper_joint1=.05, left_gripper_joint2=.05, right_joint1=.4)
        self.snapshot.robot_state = RobotState(
            joint_state=JointState(name=list(self.q), position=list(self.q.values())),
            attached_collision_objects=[AttachedCollisionObject(
                object=CollisionObject(id='left_gripper_right_asset'))])
        self.candidates = [([.9, .058, .0, .01], self.specimen_world, np.eye(4), {})]
        self.events = []
        self.log = lambda event, **kw: self.events.append(event)
        self.state = lambda ready: ({}, self.q)
        self.pick_check = lambda: self.state(True)
        self.capture = lambda i: None
        self.settle = lambda other: None
        self.pick_world_object = lambda **kw: None
        self.pick_pregrasp_state = lambda target, pre: self.snapshot.robot_state
        self.preview_one = lambda pre: NS(error_code=NS(val=1), trajectory=path(.1, .2),
                                         trajectory_start=self.snapshot.robot_state)
        self.pick_cartesian = lambda start, goal: (path(.2, .3) if goal[2, 3] < .11
                                                   else path(.3, .4))
        self.route_scene = lambda: self.snapshot
        self.require_current_surface = lambda: None


def test_overhead_tries_intermediate_pitch_before_costly_global_plan(monkeypatch):
    # 00:47 frame: 15 deg has no exact approach IK and the 20 deg lift stalls.
    trial = Trial()
    trial.platen_bounds = [(np.array([-.25, 0., .180]), np.array([-.24, .01, .19]))]
    trial.pick_pregrasp_state = lambda target, pre: (
        trial.snapshot.robot_state if -target[2, 0] > np.sin(np.deg2rad(15.5)) else None)
    straight = trial.pick_cartesian
    def cart(start, goal):
        if goal[2, 3] > .14 and -goal[2, 0] >= np.sin(np.deg2rad(19.5)):
            raise RuntimeError('partial lift')
        return straight(start, goal)
    trial.pick_cartesian = cart
    rejections = []
    trial.log = lambda event, **kw: rejections.append(kw) if event == 'PICK_REJECTED' else None
    preview = trial.preview_one
    planned = []
    def plan(pre):
        planned.append(np.rad2deg(np.arcsin(-pre[2, 0])))
        return preview(pre)
    trial.preview_one = plan
    checked = []
    def loaded(node, contact, target, lift):
        checked.append(target)
        return [lift, path(.4, 0.)]
    monkeypatch.setattr('grasp_pick.check_platen_return', loaded)
    trial.single_pick(plan_only=True)
    assert trial.phase == 'PICK_PLANNED'
    assert planned == pytest.approx([18.])
    assert rejections[0]['stage'] == 'lift_screen'
    assert rejections[0]['pitch_deg'] == pytest.approx(20.)
    assert len(checked) == 1 and checked[0][2, 3] == pytest.approx(.097)


def test_verified_vertical_gap_limits_both_screen_and_planned_lift(monkeypatch):
    trial = Trial()  # specimen top 109 mm
    trial.platen_bounds = [([-.29, 0., .156],[-.27, .01, .18])]
    goals = []
    straight = trial.pick_cartesian
    def cart(start, goal):
        if goal[2, 3] > .11:
            goals.append(goal[2, 3])
        return straight(start, goal)
    trial.pick_cartesian = cart
    monkeypatch.setattr('grasp_pick.check_platen_return', lambda *args: [args[-1], path(.4,0.)])
    trial.single_pick(plan_only=True)
    assert goals == pytest.approx([.137, .137])
    trial.platen_bounds = [([-.29, 0., .153],[-.27, .01, .18])]
    with pytest.raises(RuntimeError, match='obstacle'):
        trial.single_pick(plan_only=True)
    assert len(goals) == 2


@pytest.mark.parametrize("start", [.4, .1])
def test_future_home_must_not_plan_from_live_camera_hold(monkeypatch, start):
    trial = Trial()
    phases = []

    def private(node, phase, *, scene_override, **kw):
        phases.append(phase)
        state = scene_override.robot_state
        assert not scene_override.is_diff and not state.is_diff
        assert state.attached_collision_objects[-1].link_name == 'left_tcp'
        assert [o.id for o in scene_override.world.collision_objects] == ['utm_platen_other_returns']
        if phase == 'held_home':
            assert state.joint_state.position[0] == .4
            return -1, [path(start, 0.)]
        assert phase == 'validate_transfer' and state.joint_state.position[0] == .3
        assert kw['held_paths'][1].joint_trajectory.points[0].positions[0] == .4

    monkeypatch.setattr(home_motion, 'plan', lambda *a: pytest.fail('physical HOLD replaces future start'))
    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', private)
    if start == .4:
        trial.single_pick(plan_only=True)
        assert phases == ['held_home', 'validate_transfer']
    else:
        with pytest.raises(RuntimeError, match='No candidate'):
            trial.single_pick(plan_only=True)
        assert set(phases) == {'held_home'} and 'PICK_SELECTED' not in trial.events


def test_utm_rejects_unreturnable_pick_before_selecting(monkeypatch):
    trial = Trial()

    def blocked(*args, **kwargs):
        raise RuntimeError('no loaded HOME')

    monkeypatch.setattr(grasp_pick, 'plan_platen_home', blocked)
    with pytest.raises(RuntimeError, match='No candidate.*HOME'):
        trial.single_pick(plan_only=True)
    assert 'PICK_REJECTED' in trial.events
    assert 'PICK_SELECTED' not in trial.events


def test_loaded_segments_checked_together_without_changing_world(monkeypatch):
    trial = Trial()
    checked = []

    def home(node, request, scene):
        assert request.group_name == 'left_arm'
        assert not scene.is_diff and not scene.robot_state.is_diff
        assert request.start_state.joint_state.position[0] == pytest.approx(.4)
        assert len(request.goal_constraints[0].joint_constraints) == 6
        assert all(c.position == 0 for c in request.goal_constraints[0].joint_constraints)
        assert scene.robot_state.attached_collision_objects[-1].link_name == 'left_tcp'
        return path(.4, 0.)

    def validate(node, phase, *, scene_override, held_paths, source_support):
        assert phase == 'validate_transfer'
        assert source_support == {'id': 'qm100t_fixed', 'z': .085}
        assert [o.id for o in scene_override.world.collision_objects] == ['utm_platen_other_returns']
        state = scene_override.robot_state
        assert [a.object.id for a in state.attached_collision_objects] == [
            'left_gripper_right_asset', 'grasp_search_specimen']
        q = dict(zip(state.joint_state.name, state.joint_state.position))
        assert q['left_joint1'] == .3
        assert q['right_joint1'] == .4
        assert q['left_gripper_joint1'] == pytest.approx(.045)
        assert q['left_gripper_joint2'] == pytest.approx(.045)
        assert [tr.joint_trajectory.points[-1].positions[0] for tr in held_paths] == [.4, 0.]
        checked.append(True)

    monkeypatch.setattr(grasp_pick, 'plan_platen_home', home)
    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', validate)
    trial.single_pick(plan_only=True)
    assert checked and trial.phase == 'PICK_PLANNED'
    assert 'HOME' in trial.detail
    assert len(trial.snapshot.robot_state.attached_collision_objects) == 1
    assert len(trial.snapshot.world.collision_objects) == 2
    assert trial.snapshot.robot_state.joint_state.position[0] == .1


def test_loaded_path_collision_does_not_approve_grasp(monkeypatch):
    trial = Trial()
    monkeypatch.setattr(grasp_pick, 'plan_platen_home', lambda *args: path(.4, 0.))

    def collision(*args, **kwargs):
        raise RuntimeError('collision on lift')

    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', collision)
    with pytest.raises(RuntimeError, match='No candidate'):
        trial.single_pick(plan_only=True)
    assert 'PICK_SELECTED' not in trial.events


def test_rejected_paths_finish_at_observation_without_approach_or_close(monkeypatch):
    trial = Trial()
    trial.tcp_camera = np.eye(4)
    commands = []
    trial.execute = lambda target, other: commands.append('move')
    trial.pick_gripper = lambda opening: commands.append('open' if opening else 'close')
    trial.return_scan_home = lambda: commands.append('empty home')

    def blocked(*args):
        raise RuntimeError('blocked loaded return')

    monkeypatch.setattr(grasp_pick, 'plan_platen_home', blocked)
    with pytest.raises(RuntimeError, match='No candidate'):
        trial.single_pick()
    assert commands == ['move', 'open', 'empty home']
    assert trial.events[-1] == 'PICK_FAILED_HOME_RETURNED'


def execution_trial(monkeypatch):
    """Hardware-free boundary: model measured joints and the MoveIt attachment."""
    from grasp_search import Search

    trial = Trial()
    trial.return_scan_home = Search.return_scan_home.__get__(trial)
    trial.tcp_camera = np.eye(4)
    trial.moving = False
    trial.publish = lambda: None
    trial.pick_scene = None
    trial.pick_service = lambda client, req: NS(scene=trial.snapshot)
    def live_start(state):
        state.joint_state.position = [trial.q[n] for n in state.joint_state.name]
        return state
    trial.pick_live_start = live_start
    trial.history = []
    trial.loaded = (path(.3, .4), path(.4, 0.))
    trial.closed = False

    def arm_at(value):
        for i in range(1, 7):
            trial.q[f'left_joint{i}'] = value

    def pose_goal(target, other):
        arm_at(.2)
        trial.history.append('pose')

    def gripper(opening):
        trial.history.append('open' if opening else 'close')
        trial.closed = not opening
        if not opening:
            trial.q.update(left_gripper_joint1=.045, left_gripper_joint2=.045)
        return True

    def attach():
        held = trial.place_attachment(trial.pick_contact_tcp)
        trial.snapshot.robot_state.attached_collision_objects.append(held)

    def cartesian(start, goal):
        if trial.closed:
            raise RuntimeError('replanned after close')
        return path(.2, .3) if goal[2, 3] < .11 else trial.loaded[0]

    def run(segment, *, for_capture=False):
        assert for_capture == (segment is trial.loaded[0])
        arm_at(segment.joint_trajectory.points[-1].positions[0])
        trial.history.append(segment)

    def validate(node, phase, **kw):
        if 'scene_override' in kw:
            return
        trial.history.append(phase)
        if phase == 'validate_transfer':
            assert tuple(kw['held_paths']) == trial.loaded
        else:
            assert kw['trajectory_to_check'] is trial.loaded[1]

    trial.execute = pose_goal
    trial.pick_cartesian = cartesian
    trial.pick_gripper = gripper
    trial.pick_attach_object = attach
    trial.pick_run_trajectory = run
    trial.verify_lift = lambda *args: trial.history.append('verified')
    monkeypatch.setattr(grasp_pick, 'plan_platen_home', lambda *args: trial.loaded[1])
    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', validate)
    return trial


def test_pick_validates_and_runs_same_loaded_pair_after_close(monkeypatch):
    trial = execution_trial(monkeypatch)
    trial.single_pick()
    assert trial.history[trial.history.index('close'):] == [
        'close', 'validate_transfer', trial.loaded[0], 'verified', 'validate_lift', trial.loaded[1]]
    assert trial.phase == 'PICK_DONE' and trial.closed
    assert trial.q['left_joint2'] == 0 and trial.q['right_joint1'] == .4


@pytest.mark.parametrize('drift', [False, True])
def test_overhead_return_validates_withdrawal_and_rechecks_home_start(monkeypatch, drift):
    trial = execution_trial(monkeypatch)
    trial.platen_bounds = [(np.array([-.28,.01,.165]),np.array([-.27,.02,.18]))]
    trial.specimen_world[2,3] = .097
    lift = trial.loaded[0]
    withdrawal, home = path(.4,.5), path(.5,0.)
    original = trial.pick_cartesian
    def cart(start, goal):
        if start.joint_state.position[0] == pytest.approx(.4):
            assert goal[0,3] > -.20
            assert goal[2,3] == pytest.approx(.097)
            return withdrawal
        return original(start,goal)
    trial.pick_cartesian = cart
    def plan(node, request, diff):
        assert request.start_state.joint_state.position[0] == pytest.approx(.5)
        return home
    monkeypatch.setattr(grasp_pick,'plan_platen_home',plan)
    def validate(node, phase, **kw):
        if phase == 'validate_transfer':
            assert kw['held_paths'] == [lift, withdrawal, home]
        else:
            assert phase == 'validate_lift'
            trial.history.append(('checked',kw['trajectory_to_check']))
    monkeypatch.setattr(graspnet_mtc_pick,'plan_segments',validate)
    run = trial.pick_run_trajectory
    def measured(segment, **kwargs):
        run(segment, **kwargs)
        if drift and segment is withdrawal:
            trial.q['left_joint2'] += .05
    trial.pick_run_trajectory = measured
    if drift:
        with pytest.raises(RuntimeError,match='start'):
            trial.single_pick()
        assert home not in trial.history and trial.closed
    else:
        trial.single_pick()
        assert trial.history[-5:] == ['verified',('checked', withdrawal),withdrawal,('checked',home),home]
        assert trial.phase == 'PICK_DONE' and trial.closed


@pytest.mark.parametrize('change', ['drift', 'lost', 'stop', 'collision'])
def test_no_home_if_lift_or_scene_invalidated(monkeypatch, change):
    trial = execution_trial(monkeypatch)

    def after_lift(*args):
        if change == 'drift':
            trial.q['left_joint2'] += .03
        elif change == 'lost':
            trial.snapshot.robot_state.attached_collision_objects.pop()
        elif change == 'stop':
            trial.stop_event.set()
        else:
            def reject(*args, **kwargs):
                raise RuntimeError('new obstacle')
            monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', reject)

    trial.verify_lift = after_lift
    with pytest.raises(RuntimeError, match='start|attachment|Canceled|new obstacle'):
        trial.single_pick()
    assert trial.history[-1] is trial.loaded[0]
    assert trial.closed and 'HOME_RETURN_DONE' not in trial.events


def test_bad_home_endpoint_rejected_before_approach(monkeypatch):
    trial = execution_trial(monkeypatch)
    trial.loaded[1].joint_trajectory.points[-1].positions[1] = .3
    with pytest.raises(RuntimeError, match='No candidate'):
        trial.single_pick(plan_only=True)
    assert not trial.history


@pytest.mark.parametrize('problem', ['not_home', 'attachment_lost'])
def test_no_pick_success_on_unconfirmed_home(monkeypatch, problem):
    trial = execution_trial(monkeypatch)
    move = trial.pick_run_trajectory
    def slipping(segment, **kwargs):
        move(segment, **kwargs)
        if segment is trial.loaded[1]:
            if problem == 'not_home':
                trial.q['left_joint2'] = .12
            else:
                trial.snapshot.robot_state.attached_collision_objects.pop()
    trial.pick_run_trajectory = slipping
    with pytest.raises(RuntimeError, match='HOME|attachment'):
        trial.single_pick()
    assert 'HOME_RETURN_DONE' not in trial.events
    assert trial.closed and trial.history[-1] is trial.loaded[1]


def mtc_trial(monkeypatch, finger=.045):
    import mtc_printer_pick as route
    from rebot_vr_mock.grasp_geometry import fk

    n = Trial()
    n.run_dir = NS(name='replay')
    n.pick_object.primitives[0].dimensions[1] = 2 * finger
    n.route_lease_token = 'lease'
    n.moving = False
    n.pick_apply = None
    n.pick_service = lambda *_: NS(success=True)
    n.assert_scan_empty = lambda: None
    n.pick_live_start = lambda state: state
    n.pick_check = lambda: ({'raw': {'left': [0.] * 6 + [n.q['left_gripper_joint1'] * 140]}}, n.q)
    n.actions = []
    n.snapshot.world.collision_objects = []
    diff = PlanningScene(is_diff=True)
    diff.world.collision_objects = [n.pick_object, CollisionObject(id='utm_platen_other_returns')]
    def move(p, **kw):
        n.actions.append(('move', p))
        n.snapshot.robot_state = n.pick_end_state(n.snapshot.robot_state, p)
        n.q.update(zip(p.joint_trajectory.joint_names, p.joint_trajectory.points[-1].positions))
    def grip(opening):
        n.actions.append(('open' if opening else 'close', None))
        n.q.update(left_gripper_joint1=.05 if opening else n.width,
                   left_gripper_joint2=.05 if opening else n.width)
        if not opening and not n.width:
            n.stop_unconfirmed_closure('failure', 'Measured empty closure')
        if not opening and not n.contact:
            n.stop_unconfirmed_closure('insufficient', 'No fresh, stable gripper contact estimate')
        return True
    def attach(attachment):
        n.actions.append(('attach', None))
        n.snapshot.robot_state.attached_collision_objects.append(attachment)
    n.width = .045
    n.contact = True
    n.pick_gripper = grip
    n.pick_run_trajectory = move
    n.pick_attach_object = attach
    def plan(_, phase, **kw):
        n.actions.append((phase, kw))
    monkeypatch.setattr(route, 'plan_segments', plan)
    monkeypatch.setattr(route, 'set_phase', lambda *_: None)
    monkeypatch.setattr(route, 'read_robot_state', lambda _: n.snapshot.robot_state)
    paths = dict(zip(route.ARM_STAGES, (path(.1,.2), path(.2,.3), path(.3,.4), path(.4,.5), path(.5,0.))))
    merged = dict(trajectory=path(.3,0.), targets=['lift','exit','home'],
                  validation_paths=[paths['lift'], path(.4,0.)])
    report = {'_continuous_paths': {'lift': merged}}
    target = fk(n.model, n.q)['left_tcp']
    n.job = dict(source='utm_platen', held=False, home_reached=False)
    n.run = lambda: route.execute_route(n, n.job, n, diff, target, finger, paths, report)
    n.prepare = lambda: route.prepare_platen_return(n, diff, finger, paths, report, path(.1,0.))
    return n, paths, merged


@pytest.mark.parametrize('box_mm,grip_mm', [
    (89.79785, 71.63000), (89.15115, 68.41852), (65.67495, 49.83767),
    (79.28599, 56.60385),
])
def test_utm_confirmed_contact_returns_without_visual_width_veto(monkeypatch, box_mm, grip_mm):
    n, _, merged = mtc_trial(monkeypatch, box_mm / 2000.)
    n.width = grip_mm / 2000.
    n.prepare()
    n.actions.clear()
    n.run()
    assert [a for a, _ in n.actions] == ['move','move','close','attach','move']
    assert n.actions[-1][1] is merged['trajectory']
    assert n.job['held'] and n.job['home_reached']


def test_utm_loaded_preflight_covers_whole_rail_before_approach(monkeypatch):
    n, _, merged = mtc_trial(monkeypatch, .039643)
    n.prepare()
    intervals = []
    for phase, args in n.actions:
        if phase != 'validate_transfer':
            continue
        assert args['held_paths'] is merged['validation_paths']
        js = args['scene_override'].robot_state.joint_state
        centers = [js.position[js.name.index(f'left_gripper_joint{i}')] for i in (1, 2)]
        assert centers[0] == centers[1]
        span = args['platen_finger_span_m']
        assert 0 < span <= .008
        intervals.append((centers[0] - span, centers[0] + span))
    end = 0.
    for lo, hi in sorted(intervals):
        assert lo <= end + 1e-10
        end = max(end, hi)
    assert end == pytest.approx(.05)
    assert all(a not in ('move', 'close', 'attach') for a, _ in n.actions)


def test_utm_validates_loaded_and_empty_before_entry_only(monkeypatch):
    n, paths, merged = mtc_trial(monkeypatch)
    n.prepare()
    assert not n.snapshot.world.collision_objects
    plans = dict(n.actions)
    loaded = plans['validate_transfer']
    assert loaded['held_paths'] is merged['validation_paths']
    future = loaded['scene_override']
    assert [o.id for o in future.world.collision_objects] == ['utm_platen_other_returns']
    assert future.robot_state.attached_collision_objects[-1].object.id == n.pick_object.id
    assert 'validate_retreat' in plans
    n.actions.clear()
    n.run()
    assert [a for a, _ in n.actions] == ['move','move','close','attach','move']
    assert n.actions[-1][1] is merged['trajectory']
    assert n.job['home_reached'] and n.job['held']


def test_utm_through_home_is_one_loaded_goal_to_taught_pose(monkeypatch):
    n, paths, merged = mtc_trial(monkeypatch)
    paths['held_pose'] = path(0., -.45)
    merged['targets'].append('held_pose')
    merged['trajectory'] = path(.3, -.45)
    merged['validation_paths'][1] = path(.4, -.45)
    n.job['held_goal'] = {f'left_joint{i}': -.45 for i in range(1,7)}
    n.prepare()
    assert dict(n.actions)['validate_transfer']['held_paths'] is merged['validation_paths']
    n.actions.clear()
    n.run()
    assert [a for a,_ in n.actions] == ['move','move','close','attach','move']
    assert n.actions[-1][1] is merged['trajectory']
    assert n.job['held'] and n.job['held_goal_reached'] and not n.job['home_reached']


def test_utm_rejects_separate_actions_when_pass_through_requested(monkeypatch):
    n, paths, merged = mtc_trial(monkeypatch)
    paths['held_pose'] = path(0., -.45)
    with pytest.raises(RuntimeError, match='continuous'):
        n.prepare()
    assert not n.actions


def test_utm_cannot_enter_without_returns(monkeypatch):
    n, _, _ = mtc_trial(monkeypatch)
    with pytest.raises(RuntimeError, match='preplanned'):
        n.run()
    assert not n.actions


def test_utm_rejects_incomplete_continuous_return_before_approach(monkeypatch):
    n, _, merged = mtc_trial(monkeypatch)
    merged['targets'] = ['lift','exit']
    with pytest.raises(RuntimeError, match='incomplete'):
        n.prepare()
    assert not any(a == 'move' for a, _ in n.actions)


def test_utm_reverse_preserves_timing_and_changes_velocity_sign():
    from mtc_printer_pick import reverse_approach
    original = path(.2,.3)
    sample = JointTrajectoryPoint(positions=[.24]*6, velocities=[.2]*6, accelerations=[-.07]*6)
    sample.time_from_start.nanosec = 300_000_000
    original.joint_trajectory.points.insert(1, sample)
    reverse = reverse_approach(original)
    point = reverse.joint_trajectory.points[1]
    assert point.time_from_start.nanosec == 700_000_000
    assert point.velocities[0] == -.2 and point.accelerations[0] == -.07
    assert sample.time_from_start.nanosec == 300_000_000 and sample.velocities[0] == .2


def test_utm_after_arrival_uses_prepared_grasp_not_a_second_cloud_fit(monkeypatch):
    n, _, merged = mtc_trial(monkeypatch, .044108)
    n.prepare()
    n.actions.clear()
    # Only the capture/plan step owns the cloud. Execution must not refit
    # the part using the controller's slightly different settled TCP.
    n.fused = None
    n.pick_object.primitives[0].dimensions[1] = .088216
    n.specimen_world = None
    n.run()
    assert [a for a, _ in n.actions] == ['move','move','close','attach','move']
    assert n.actions[-1][1] is merged['trajectory']
    assert n.job['held'] and n.job['home_reached']


def test_utm_cannot_enter_if_planned_contact_misses_open_jaws(monkeypatch):
    from mtc_printer_pick import PlatenContactDoesNotFit
    n, _, _ = mtc_trial(monkeypatch)
    n.specimen_world[1,3] += .02
    with pytest.raises(PlatenContactDoesNotFit, match='outside open jaw'):
        n.prepare()
    assert not any(a in ('move','close','attach') for a, _ in n.actions)


@pytest.mark.parametrize('miss', ['empty','obstruction','stop'])
def test_utm_empty_or_uncertain_no_attachment_or_replan(monkeypatch, miss):
    n, paths, _ = mtc_trial(monkeypatch)
    n.prepare()
    n.actions.clear()
    if miss == 'empty':
        n.width = 0.
    if miss == 'obstruction':
        n.width = .00512
        n.contact = False
    if miss == 'stop':
        move = n.pick_run_trajectory
        def stopped(p, **kw):
            move(p, **kw)
            if p is paths['grasp']:
                n.stop_event.set()
                raise RuntimeError('Canceled')
        n.pick_run_trajectory = stopped
    with pytest.raises(RuntimeError):
        n.run()
    assert not n.job['held']
    assert all(a in ('move','close','open') for a, _ in n.actions)
    moves = [p for a, p in n.actions if a=='move']
    if miss in ('stop','obstruction'):
        assert moves == [paths['pregrasp'], paths['grasp']]
        assert not n.job['home_reached']
    else:
        assert [p.joint_trajectory.points[-1].positions[0] for p in moves] == [.2,.3,.2,.1,0.]
        assert n.job['home_reached']
        assert n.verification['action'] == 'returned_empty'
        assert ('close',None) in n.actions and ('open',None) in n.actions


def test_utm_never_uses_stale_return_after_world_change(monkeypatch):
    n, _, _ = mtc_trial(monkeypatch)
    n.prepare()
    n.actions.clear()
    grip = n.pick_gripper
    def changed(opening):
        n.snapshot.world.collision_objects.append(CollisionObject(id='different_fixture'))
        return grip(opening)
    n.pick_gripper = changed
    with pytest.raises(RuntimeError, match='geometry changed'):
        n.run()
    assert [a for a, _ in n.actions] == ['move','move','close']


def test_utm_rejects_disconnected_empty_home_before_any_motion(monkeypatch):
    import mtc_printer_pick as route
    n, paths, _ = mtc_trial(monkeypatch)
    diff = PlanningScene(is_diff=True)
    diff.world.collision_objects = [n.pick_object]
    with pytest.raises(ValueError, match='live retained command'):
        route.prepare_platen_return(n, diff, .045, paths, {}, path(.25,0.))
    assert not n.actions


def test_one_request_covers_the_same_platen_apertures(monkeypatch):
    n, _, merged = mtc_trial(monkeypatch, .039643)
    n.prepare()
    intervals = []
    for phase, args in n.actions:
        if phase == 'validate_transfer':
            js = args['scene_override'].robot_state.joint_state
            center = js.position[js.name.index('left_gripper_joint1')]
            intervals.append(dict(center_m=center, span_m=args['platen_finger_span_m']))
    n.actions.clear()
    from types import SimpleNamespace
    n.pick_planner = SimpleNamespace(platen_sweeps=True)
    n.prepare()
    [batch] = [args for phase,args in n.actions if phase == 'validate_transfer']
    assert batch['held_paths'] is merged['validation_paths']
    assert len(intervals) == 4
    assert batch['platen_sweeps'] == intervals
    assert all(a not in ('move', 'close', 'attach') for a, _ in n.actions)


@pytest.mark.parametrize('paired', [False, True])
def test_platen_queue_waits_for_loaded_and_empty_returns(monkeypatch, tmp_path, paired):
    import json
    import mtc_printer_pick as route
    from connected_pick import ContinuationLane
    from rclpy.serialization import serialize_message
    n, paths, merged = mtc_trial(monkeypatch)
    changes = PlanningScene(is_diff=True)
    changes.world.collision_objects = [n.pick_object, CollisionObject(id='utm_platen_other_returns')]
    stages = list(paths)
    report = dict(index=7, segments=len(paths), mtc_graph={}, arm_stages=stages,
                  continuous_segments=[dict(targets=merged['targets'], validation_segments=2)])
    (tmp_path/'result.json').write_text(json.dumps(report))
    for i, trajectory in enumerate(paths.values()):
        (tmp_path/f'segment-{i}.cdr').write_bytes(serialize_message(trajectory))
    (tmp_path/'continuous-0.cdr').write_bytes(serialize_message(merged['trajectory']))
    for i, trajectory in enumerate(merged['validation_paths']):
        (tmp_path/f'continuous-0-validation-{i}.cdr').write_bytes(serialize_message(trajectory))
    results = {}
    solve = route._connected_solver(n, None, changes, n.snapshot, [dict(index=7, closed_finger=.045)],
                                    [tuple(stages)], True, results, return_home=lambda: path(.1,0.))
    lane = ContinuationLane(tmp_path, Event())
    n.pick_planner = type('Planner', (), dict(paired_return=paired))()
    def validate(view, phase, **kw):
        assert not results
        scene = kw['scene_override']
        assert lane.same_world(scene, retreat=phase == 'validate_retreat')
        ids = [obj.id for obj in scene.world.collision_objects]
        assert 'utm_platen_other_returns' in ids
        assert ('grasp_search_specimen' in ids) == (phase == 'validate_retreat')
        n.actions.append(phase)
        if phase == 'validate_transfer':
            assert kw['held_paths'] == merged['validation_paths'] and kw['platen_sweeps']
            if paired:
                opened, retreat = kw['empty_return']
                assert all(a.object.id != n.pick_object.id for a in opened.attached_collision_objects)
                assert len(retreat) == 3
                assert scene.robot_state.attached_collision_objects[-1].link_name == 'left_tcp'
            else:
                assert 'empty_return' not in kw
    monkeypatch.setattr(route, 'plan_segments', validate)
    solve(lane)
    assert n.actions == (['validate_transfer'] if paired else ['validate_retreat','validate_retreat','validate_transfer'])
    assert len(results[7].checked_return['_platen_retreat']) == 3
    assert results[7].checked_return['_platen_attachment'].link_name == 'left_tcp'
    assert not n.snapshot.world.collision_objects


def test_standalone_platen_return_with_paired_protocol_worker(monkeypatch):
    # A held-place continuation uses a resident worker without a candidate lane.
    n, _, _ = mtc_trial(monkeypatch, .039643)
    n.pick_planner = type('ResidentWorker', (), dict(platen_sweeps=True, paired_return=True))()
    n.prepare()
    assert [op for op, _ in n.actions] == ['validate_retreat', 'validate_retreat', 'validate_transfer']
    assert n.actions[-1][1]['platen_sweeps'] and 'empty_return' not in n.actions[-1][1]
