"""Run the scale continuation with real geometry and isolated IO endpoints."""
from copy import deepcopy
from types import SimpleNamespace as NS

import numpy as np
import pytest

pytest.importorskip('rclpy')
pytest.importorskip('moveit_msgs')

from moveit_msgs.msg import AttachedCollisionObject, CollisionObject, PlanningScene
from shape_msgs.msg import SolidPrimitive
from trajectory_msgs.msg import JointTrajectory

from grasp_pick import PickMixin
from grasp_place import PlaceMixin, matrix
from mtc_weigh_transfer import run_weigh_transfer
from rebot_tasks.mtc_spec import WEIGH_RUN_STEPS, WEIGH_LEGACY_RUN_STEPS
from rebot_vr_mock.grasp_search import Region
from scan_motion import pose
from utm_specimen_faces import CARRY_IK_SEED, PREGRASP_IK_SEED


@pytest.mark.parametrize('side', ['left', 'right'])
def test_table_cartesian_keeps_future_scene_and_checks_compact_result(side, tmp_path, monkeypatch):
    from pathlib import Path
    from builtin_interfaces.msg import Duration
    from moveit_msgs.srv import GetCartesianPath
    from rclpy.serialization import deserialize_message, serialize_message
    from trajectory_msgs.msg import JointTrajectoryPoint
    import pick_planner_worker as worker

    root = tmp_path / '.runtime/task-console'
    root.mkdir(parents=True)
    monkeypatch.setattr(worker, 'ROOT', tmp_path)
    planner = worker.PickPlannerWorker(tmp_path / 'planner.log')
    planner.compact_cartesian = True
    node = NS(side=side, pick_planner=planner, stop_event=planner.closing)
    start = PlanningScene().robot_state
    start.attached_collision_objects = [
        AttachedCollisionObject(link_name=side+'_tcp', object=CollisionObject(id='grasp_search_specimen')),
        AttachedCollisionObject(object=CollisionObject(id=side+'_gripper_left_asset'))]
    result = GetCartesianPath.Response(fraction=1.)
    result.error_code.val = 1
    result.solution.joint_trajectory.points = [
        JointTrajectoryPoint(), JointTrajectoryPoint(time_from_start=Duration(sec=1))]

    def respond(command, canceled):
        assert command['compact_cartesian'] and not canceled()
        folder = root / Path(command['directory']).name
        req = deserialize_message((folder/'cartesian.cdr').read_bytes(), GetCartesianPath.Request)
        assert req.start_state == start and req.avoid_collisions
        assert (req.group_name, req.link_name) == (side+'_arm', side+'_tcp')
        assert req.max_step == .004
        assert (req.max_velocity_scaling_factor, req.max_acceleration_scaling_factor) == (.8, .7)
        (folder/'cartesian-result.cdr').write_bytes(serialize_message(result))

    monkeypatch.setattr(planner, '_request', respond)
    def query():
        return PickMixin.pick_cartesian(node, start, np.eye(4), max_step=.004, scaling=(.8, .7), compact=True)
    assert query() == result.solution
    result.fraction = .8
    with pytest.raises(RuntimeError, match='incomplete or colliding'):
        query()
    assert not list(root.iterdir())


@pytest.mark.parametrize('side', ['left', 'right'])
def test_empty_jaw_withdraws_vertically_before_home_only_on_linked_miss(side, monkeypatch):
    from threading import Event
    import table_miss

    events = []
    start = PlanningScene().robot_state
    tcp = np.eye(4)
    tcp[:3, 3] = [.345, .085 if side == 'left' else -.085, .035]
    node = NS(side=side, moving=False, stop_event=Event(), model=None, scene_has_payload=False,
              point_release_pending=False, route_lease_token='lease', pick_check=lambda: None,
              place_state=lambda: start, log=lambda *a, **kw: None, go_home=events.append)
    lease = NS(close=lambda: events.append('release'))
    monkeypatch.setattr(table_miss, 'fk', lambda *a: {side+'_tcp': tcp})
    def solve(state, goal, **kwargs):
        assert state is start
        np.testing.assert_allclose(goal[:3,:3], tcp[:3,:3])
        np.testing.assert_allclose(goal[:3,3]-tcp[:3,3], [0,0,.055])
        return NS(joint_trajectory=JointTrajectory())
    node.pick_cartesian = solve
    node.pick_run_trajectory = lambda segment, **kw: events.append(segment.joint_trajectory.header.frame_id)
    job = dict(run_id='example')
    def recover(width):
        return table_miss.return_empty_gripper(node, job, lease, width, .057)
    monkeypatch.setattr(table_miss, 'recovery_enabled', lambda _: False)
    assert not recover(.010)
    monkeypatch.setattr(table_miss, 'recovery_enabled', lambda _: True)
    assert not recover(.027)
    node.stop_event.set()
    assert not recover(.010)
    node.stop_event.clear()
    assert not events
    assert recover(.010)
    assert events == ['object-scan:lease', 'release', 'home_'+side]


def test_encode_shared_poses_is_exact_and_scoped_to_one_request():
    from mtc_weigh_transfer import encode_candidate_poses
    from grasp_mtc_bridge import _pose
    pose = np.eye(4)
    shifted = pose.copy()
    shifted[2, 3] = 1e-12
    rows = [{'a': pose, 'b': pose.copy()}, {'a': shifted, 'b': pose}]
    expected = [{k: _pose(v) for k, v in row.items()} for row in rows]
    assert encode_candidate_poses(rows, ('a', 'b')) == 2
    assert rows == expected
    assert encode_candidate_poses([{'a': pose}], ('a',)) == 1
    with pytest.raises(ValueError, match='Invalid grasp pose'):
        encode_candidate_poses([{'a': pose.ravel()}], ('a',))


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    import graspnet_mtc_pick
    import moveit_motion
    import scale_weigh
    import scale_transfer_geometry
    monkeypatch.setattr('mtc_weigh_transfer.reference_frames', lambda *args: None)

    def make(side='right', operation='run', measurement_error=False, lift_for_weigh=False):
        events, planned, released, attached, release_inputs = [], {}, [], [], []
        scene = PlanningScene()
        obj = CollisionObject(id='grasp_search_specimen')
        obj.header.frame_id = side + '_tcp'
        # Both pose levels contribute to the attachment, including a rotation.
        parent = np.eye(4)
        parent[:3, :3] = [[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]]
        from scipy.spatial.transform import Rotation
        parent[:3,:3] = Rotation.from_euler('Y', -10 if side=='right' else -15, degrees=True).as_matrix() @ parent[:3,:3]
        parent[:3, 3] = [.008, -.013, .021]
        local = np.eye(4)
        local[:3, 3] = [.012, -.017, .009]
        obj.pose, obj.primitive_poses = pose(parent), [pose(local)]
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.03, .035, .04])]
        scene.robot_state.attached_collision_objects = [AttachedCollisionObject(link_name=side+'_tcp', object=obj)]
        reference = np.eye(4)
        reference[:3, 3] = [.25, 0., .02]
        supports = {
            'scale_pan': Region(.25, -.3, 0., .13, surface='scale_pan', z=.083, circle=True),
            'utm_platen': Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367),
        }
        node = NS(side=side, other='left' if side=='right' else 'right',
            a=NS(output=tmp_path), specimen_world=reference, moving=False, point_release_pending=False,
            scene_has_payload=True, route_lease_token='route', pick_scene=object(), pick_apply=object(),
            select_arm=lambda selected: None, state=lambda physical: ({}, {}),
            route_scene=lambda: deepcopy(scene), pick_live_start=deepcopy,
            read_search_surface=lambda name: (supports[name], 1),
            publish=lambda: None, log=lambda *args, **kwargs: None,
            pick_check=lambda: ({}, {}), pick_end_state=lambda state, path: deepcopy(state),
            pick_gripper=lambda opening: events.append(('gripper', opening)) or True,
            route_lease=lambda action: events.append(('lease', action)),
            finish_route_lease=lambda: events.append(('lease', 'finish')),
            go_home=lambda target: events.append(('recovery_home', target)))
        node.pick_open_state = lambda state: PickMixin.pick_open_state(node, state)
        node.pick_service = lambda client, request: NS(scene=deepcopy(scene), success=True)
        def release_preview(state, tcp, point, **options):
            release_inputs.append(deepcopy(state.attached_collision_objects[0]))
            return PlaceMixin.released_scene(node, state, tcp, point, **options)
        node.released_scene = release_preview
        def release(result, context):
            released.append(deepcopy(result))
            node.pick_object = deepcopy(result.world.collision_objects[-1])
            node.specimen_world = matrix(node.pick_object.pose) @ matrix(node.pick_object.primitive_poses[0])
            node.scene_has_payload = False
            events.append(('scene', 'release'))
        node.release_point_scene = release
        node.place_attachment = lambda target: PlaceMixin.place_attachment(node, target)
        def attach(*, attachment):
            attached.append(deepcopy(attachment))
            node.scene_has_payload = True
            events.append(('scene', 'attach'))
        node.pick_attach_object = attach
        def move(path, *, check, settle):
            check()
            events.append(('move', path.name))
        node.pick_run_trajectory = move

        candidates = scale_transfer_geometry.scale_transfer_candidates
        def geometry(*args, **kwargs):
            choices, placements = candidates(*args, **kwargs)
            planned['placements'] = placements
            return choices, placements
        monkeypatch.setattr(scale_transfer_geometry, 'scale_transfer_candidates', geometry)
        def plan(node, phase, *, candidates, mtc, **kwargs):
            from table_regrasp import TABLE_ARM_TARGETS
            planned.update(candidates=deepcopy(candidates), options=kwargs)
            names = [step['target'] for step in mtc['branches'][0]['stages']
                     if step.get('target') in (*scale_transfer_geometry.POSE_TARGETS, *TABLE_ARM_TARGETS,
                                               'home_transit', 'table_home_transit', 'exit', 'home')]
            paths = [NS(name=name, joint_trajectory=JointTrajectory()) for name in names]
            return 0, paths, {'arm_stages': names, 'mtc_graph': {'stages': [{'id': 'route', 'type': 'SerialContainer'}]}}
        monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', plan)
        monkeypatch.setattr(moveit_motion, 'rviz_planning_scaling', lambda: (.1, .1))
        monkeypatch.setattr(scale_weigh, 'CasScale', lambda: NS(verify_ready=lambda: events.append(('scale', 'ready'))))
        def read(reader, *, check, timeout_s):
            check()
            events.append(('scale', 'read'))
            if measurement_error:
                raise scale_weigh.ScaleReadError('No scale response')
            return 12.3, [NS(sequence=1), NS(sequence=2), NS(sequence=3)]
        monkeypatch.setattr(scale_weigh, 'collect_stable_weight', read)
        steps = [dict(id=f's{i}', name=step[0], **(
            dict(operation='read_weight', timeout_s=12) if step[0]=='read_weight' else
            dict(action=step[0]) if len(step)==1 else dict(target=step[0], solver=step[1])))
            for i, step in enumerate(WEIGH_LEGACY_RUN_STEPS if lift_for_weigh else WEIGH_RUN_STEPS)]
        job = dict(job_id='test', side=side, operation=operation, mtc=dict(grasp_profile='weigh_transfer',
            strategy='fallbacks', branches=[dict(id='route', name='Scale to UTM', stages=steps)]))
        return NS(node=node, job=job, planned=planned, released=released, attached=attached,
                  release_inputs=release_inputs, events=events, initial=deepcopy(obj))
    return make


@pytest.mark.parametrize('side', ['right', 'left'])
def test_plan_only_sends_arm_specific_seeds_and_both_supports(runtime, side):
    case = runtime(side, operation='plan')
    previous_goal_side = 'left' if side == 'right' else 'right'
    case.node.grasp_goal_side = previous_goal_side
    run_weigh_transfer(case.node, case.job)
    for candidate in case.planned['candidates']:
        if side=='right':
            from scale_transfer_geometry import RIGHT_SCALE_CARRY_SEED, RIGHT_UTM_CARRY_SEED
            assert candidate['scale_carry_seed'] == RIGHT_SCALE_CARRY_SEED
            assert candidate['carry_seed'] == RIGHT_UTM_CARRY_SEED
        else:
            from scale_transfer_geometry import LEFT_SCALE_CARRY_SEED, LEFT_UTM_CARRY_SEED
            assert candidate['scale_carry_seed'] == LEFT_SCALE_CARRY_SEED != PREGRASP_IK_SEED
            assert candidate['carry_seed'] == LEFT_UTM_CARRY_SEED != CARRY_IK_SEED
    assert [support.surface for support in case.planned['options']['supports']] == ['scale_pan', 'utm_platen']
    assert case.events == []
    assert case.node.grasp_goal_side == previous_goal_side
    assert case.job['measurement_state'] == 'not_executed' and case.job['weight_g'] is None


@pytest.mark.parametrize('side', ['left', 'right'])
def test_weigh_execution_follows_selected_arm_goal_through_home(runtime, side):
    case = runtime(side)
    move = case.node.pick_run_trajectory
    followed = []
    def follow(path, **kwargs):
        assert getattr(case.node, 'grasp_goal_side', None) == side
        followed.append(path.name)
        return move(path, **kwargs)
    case.node.pick_run_trajectory = follow
    run_weigh_transfer(case.node, case.job)
    assert followed[-1] == 'home'
    assert case.node.grasp_goal_side == side


@pytest.mark.parametrize("side", ["left", "right"])
def test_connected_continuation_preplans_without_motion_and_reuses_full_route(runtime, monkeypatch, side):
    from mtc_continuation import continuation_key
    import graspnet_mtc_pick
    case = runtime(side)
    case.job.update(run_id='one-execution', node_id='connected-transfer')
    prepared = run_weigh_transfer(case.node, dict(case.job),
                                  scene_override=case.node.route_scene(), plan_only=True)
    assert case.events == []
    case.node.prepared_continuations = {continuation_key(case.job): prepared}
    # Serializing/reconstructing the measured attachment changes its final
    # decimals without changing the accepted cached route or release geometry.
    measured_scene=case.node.route_scene()
    measured_scene.robot_state.attached_collision_objects[0].object.primitive_poses[0].position.x+=1e-8
    case.node.route_scene=lambda:deepcopy(measured_scene)
    def unexpected_replan(*args, **kwargs):
        raise AssertionError('An unchanged connected route must not be solved twice')
    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', unexpected_replan)
    monkeypatch.setattr('mtc_weigh_transfer.reference_frames', unexpected_replan)
    case.node.released_scene = unexpected_replan
    case.node.pick_end_state = unexpected_replan
    import mtc_transfer
    phases=[]
    set_phase=mtc_transfer.set_phase
    def observe_phase(node, phase, detail):
        phases.append(phase)
        return set_phase(node,phase,detail)
    monkeypatch.setattr(mtc_transfer,'set_phase',observe_phase)
    run_weigh_transfer(case.node, case.job)
    assert case.job['home_reached'] and case.job['weight_g'] == 12.3
    assert 'PLANNING' not in phases


def table_case(runtime, side, axis, *, via_home=False):
    from rebot_tasks.mtc_spec import with_table_regrasp
    case = runtime(side, measurement_error=True, lift_for_weigh=True)
    job = case.job
    job.update(run_id='xy', node_id='through-table', printer_yaw_rad=np.pi / 2)
    spec = job['mtc']
    spec['table_regrasp'] = dict(axis=axis, point_xy_m=[.345, .085 if side == 'left' else -.085],
                                 print_yaw_deg=0)
    old = spec['branches'][0]['stages']
    by_key = {entry.get('target') or entry.get('action') or entry.get('operation'): entry for entry in old}
    spec['branches'][0]['stages'] = [
        by_key.get(s[0], dict(id=s[0], name=s[0], **(
            dict(target=s[0], solver=s[1]) if len(s) == 2 else dict(action=s[0]))))
        for s in with_table_regrasp(WEIGH_LEGACY_RUN_STEPS, via_home=via_home)]
    return case


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('axis', ['x', 'y'])
def test_table_home_blends_into_utm_without_a_second_action_goal(runtime, side, axis):
    from mtc_continuation import continuation_key
    case = table_case(runtime, side, axis, via_home=True)
    node, job = case.node, case.job
    stages = job['mtc']['branches'][0]['stages']
    i = next(i for i, s in enumerate(stages) if s.get('target') == 'table_carry')
    stages.insert(i, dict(id='scale-pass', name='To table', target='home_transit', solver='ompl'))
    prepared = run_weigh_transfer(node, dict(job), scene_override=node.route_scene(), plan_only=True)
    report = prepared['solution'][2]
    report['_continuous_paths'] = {
        waypoint: dict(targets=[waypoint, destination],
                       trajectory=NS(name=destination+'-via-home', joint_trajectory=JointTrajectory()))
        for waypoint, destination in [('home_transit', 'table_carry'), ('table_home_transit', 'carry')]}
    node.prepared_continuations = {continuation_key(job): prepared}
    run_weigh_transfer(node, job)
    motions = [v for k, v in case.events if k == 'move']
    assert 'table_carry-via-home' in motions
    assert motions[motions.index('table_lift'):] == ['table_lift', 'carry-via-home', 'hover', 'place', 'retreat', 'home']
    assert [v for k, v in case.events if k == 'gripper'] == [True, False, True, False, True]


@pytest.mark.parametrize('side,axis', [('left', 'x'), ('left', 'y'), ('right', 'x'), ('right', 'y')])
def test_table_regrasp_uses_one_plan_and_two_distinct_attachments(runtime, monkeypatch, side, axis):
    monkeypatch.setattr('table_regrasp.TABLE_PLACE_TCP_Z_CORRECTION_M', -.010)
    from mtc_continuation import continuation_key
    import graspnet_mtc_pick
    case = table_case(runtime, side, axis)
    job = case.job
    prepared = run_weigh_transfer(case.node, dict(job), scene_override=case.node.route_scene(), plan_only=True)
    assert not case.events
    case.node.prepared_continuations = {continuation_key(job): prepared}
    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', lambda *a, **kw: pytest.fail('Replanned'))
    job.pop('printer_yaw_rad')
    run_weigh_transfer(case.node, job)
    assert job['home_reached'] and job['specimen_state'] == 'on_utm' and job['measurement_state'] == 'unavailable'
    assert len(case.attached) == 2 and len(case.released) == 3
    assert [v for k, v in case.events if k == 'gripper'] == [True, False, True, False, True]
    plan = prepared['placements'][0]
    assert plan['table_tcp_z_correction_m'] == pytest.approx(-.010)
    assert plan['utm_tcp_z_correction_m'] == 0.
    table_release = plan['table']['final']
    nominal = plan['table']['object_final'] @ np.linalg.inv(
        np.linalg.inv(plan['scale']['regrasp']) @ plan['scale']['object_settled'])
    np.testing.assert_allclose(table_release[:3, 3] - nominal[:3, 3], [0., 0., -.010], atol=1e-9)
    np.testing.assert_allclose(plan['table']['pre'][:3, 3] - nominal[:3, 3], [0., 0., .055], atol=1e-9)
    np.testing.assert_allclose(table_release @ plan['regrasp_relative'],
                               plan['table']['object_final'], atol=1e-9)
    np.testing.assert_allclose(case.planned['candidates'][0]['scale_regrasp_pose']['position'],
                               (plan['scale']['regrasp'] @ plan['regrasp_relative'])[:3, 3], atol=1e-9)
    for attachment, field in zip(case.attached, ('regrasp_relative', 'table_relative')):
        obj = attachment.object
        np.testing.assert_allclose(matrix(obj.pose) @ matrix(obj.primitive_poses[0]), plan[field], atol=1e-8)
    for scene, support in zip(case.released, ('scale', 'table', 'utm')):
        obj = scene.world.collision_objects[-1]
        np.testing.assert_allclose(matrix(obj.pose) @ matrix(obj.primitive_poses[0]),
                                   plan[support]['object_settled'], atol=1.1e-5)


@pytest.mark.parametrize('side,axis', [('left', 'x'), ('left', 'y'), ('right', 'x'), ('right', 'y')])
def test_table_tcp_trim_is_the_same_after_measurement_and_on_fallback(runtime, side, axis):
    from table_regrasp import measured_table_setdown
    case = table_case(runtime, side, axis)
    prepared = run_weigh_transfer(case.node, dict(case.job), scene_override=case.node.route_scene(), plan_only=True)
    plan = prepared['placements'][0]
    assert plan['table_tcp_z_correction_m'] == pytest.approx(-.002)
    closed = plan['scale']['regrasp'].copy()
    zero = dict(plan, table_tcp_z_correction_m=0.)
    _, nominal = measured_table_setdown(zero, closed)
    np.testing.assert_allclose(plan['table']['final'][:3, 3] - nominal[:3, 3], [0, 0, -.002], atol=1e-9)
    np.testing.assert_allclose(plan['table']['pre'][:3, 3] - nominal[:3, 3], [0, 0, .055], atol=1e-9)
    closed[:3, 3] += [.002, -.001, .003]
    _, baseline = measured_table_setdown(zero, closed)
    relative, release = measured_table_setdown(plan, closed)
    np.testing.assert_allclose(release[:3, 3] - baseline[:3, 3], [0, 0, -.002], atol=1e-9)
    np.testing.assert_allclose(release @ relative, plan['table']['object_final'], atol=1e-9)
    assert plan['utm_tcp_z_correction_m'] == 0.


@pytest.mark.parametrize('side,axis,dz', [('left', 'x', -.0052), ('right', 'y', .002),
                                          ('right', 'x', -.003), ('left', 'y', 0.)])
def test_table_handoff_uses_post_close_fk_and_preserves_solved_route(runtime, monkeypatch, side, axis, dz):
    monkeypatch.setattr('table_regrasp.TABLE_PLACE_TCP_Z_CORRECTION_M', 0.)
    from mtc_continuation import continuation_key
    from rebot_vr_mock.point_place import TOUCHDOWN_MARGIN_M
    from table_setdown import TableSetdown
    from threading import Event

    case = table_case(runtime, side, axis)
    node, job = case.node, case.job
    prepared = run_weigh_transfer(node, dict(job), scene_override=node.route_scene(), plan_only=True)
    node.prepared_continuations = {continuation_key(job): prepared}
    monkeypatch.setattr('graspnet_mtc_pick.plan_segments', lambda *a, **kw: pytest.fail('Replanned'))
    plan = prepared['placements'][0]
    assert plan['table_tcp_z_correction_m'] == 0.
    pan = plan['scale']
    release = pan['final'].copy()
    release[:2, 3] += [.001, -.002]
    close = release.copy()
    close[2, 3] += dz
    joints = {f'{side}_joint{i}': 0. for i in range(1, 7)}
    node.model = object()
    node.pick_check = lambda: ({'timestamp': 3.}, dict(joints, **{side+'_joint1': 1.}))
    def fk(model, q):
        return {side+'_tcp': close if q[side+'_joint1'] else release}
    monkeypatch.setattr('rebot_vr_mock.grasp_geometry.fk', fk)
    ready = Event()
    measured = {}
    def paths(node, route, released, attachment, q, final, scaling):
        assert q[side+'_joint1'] == 1. and scaling == (.1, .1)
        obj = attachment.object
        measured.update(relative=matrix(obj.pose) @ matrix(obj.primitive_poses[0]), final=final)
        return (NS(name='corrected_down', joint_trajectory=JointTrajectory()),
                NS(name='corrected_up', joint_trajectory=JointTrajectory()), .02)
    monkeypatch.setattr('table_setdown.setdown_paths', paths)
    prepare = TableSetdown.prepare
    def observe(self, *args):
        prepare(self, *args)
        self.future.add_done_callback(lambda _: ready.set())
    monkeypatch.setattr(TableSetdown, 'prepare', observe)
    original_move = node.pick_run_trajectory
    def move(path, **kwargs):
        original_move(path, **kwargs)
        if path.name == 'table_carry':
            assert ready.wait(1.)
        # The pre-close feedback deliberately lacks the closure offset.
        return {'timestamp': 2.}, joints
    node.pick_run_trajectory = move
    run_weigh_transfer(node, job)
    assert job['home_reached'] and job['table_setdown_compute_s'] == .02
    assert job['table_setdown_delta_mm'] == pytest.approx([0., 0., dz * 1000], abs=1e-8)
    actions = [name for op, name in case.events if op == 'move']
    expected = prepared['solution'][2]['arm_stages']
    assert actions == [{'table_place': 'corrected_down', 'table_retreat': 'corrected_up'}.get(x, x)
                       for x in expected]
    placed = measured['final'] @ measured['relative']
    np.testing.assert_allclose(placed, plan['table']['object_final'], atol=1e-9)
    assert placed[2, 3] - plan['dimensions'][2] / 2 == pytest.approx(TOUCHDOWN_MARGIN_M)
    box = case.attached[1].object
    np.testing.assert_allclose(matrix(box.pose) @ matrix(box.primitive_poses[0]), plan['table_relative'], atol=1e-9)
    np.testing.assert_allclose(plan['scale']['regrasp'] @ plan['regrasp_relative'], pan['object_settled'], atol=1e-9)


@pytest.mark.parametrize('side,axis', [('left', 'x'), ('left', 'y'), ('right', 'x'), ('right', 'y')])
@pytest.mark.parametrize('outcome', ['late', 'failed'])
def test_table_update_falls_back_to_both_original_segments(runtime, monkeypatch, side, axis, outcome):
    from concurrent.futures import Future
    from mtc_continuation import continuation_key
    from table_setdown import TableSetdown

    case = table_case(runtime, side, axis)
    node, job = case.node, case.job
    solved = run_weigh_transfer(node, dict(job), scene_override=node.route_scene(), plan_only=True)
    node.prepared_continuations = {continuation_key(job): solved}
    monkeypatch.setattr('graspnet_mtc_pick.plan_segments', lambda *a, **kw: pytest.fail('Replanned'))
    pending = Future()
    if outcome == 'failed':
        pending.set_exception(RuntimeError('Cartesian service unavailable'))
    def prepare(self, released, attachment):
        # Reproduce a negative FK gap estimate at the original endpoint.
        final = self.placement['table']['final']
        self.final = final.copy()
        self.final[2, 3] += .002
        self.placement['regrasp_relative'] = np.linalg.solve(self.final, self.placement['table']['object_final'])
        self.future = pending
    monkeypatch.setattr(TableSetdown, 'prepare', prepare)
    logs = []
    node.log = lambda event, **data: logs.append((event, data))
    move = node.pick_run_trajectory
    def execute(path, **kwargs):
        if path.name == 'table_place' and outcome == 'late':
            pending.set_result((object(), object(), .01))
        move(path, **kwargs)
    node.pick_run_trajectory = execute
    run_weigh_transfer(node, job)
    assert [value for kind, value in case.events if kind == 'move'] == solved['solution'][2]['arm_stages']
    assert job['home_reached'] and job['specimen_state'] == 'on_utm'
    assert 'table_setdown_delta_mm' not in job
    assert [v['bottom_gap_mm'] for k, v in logs if k == 'MTC_TABLE_FEEDBACK_FALLBACK'] == pytest.approx([-1.5])


def test_release_preview_reuses_static_scene_without_ros_fetch_or_mutating_input(runtime):
    case = runtime()
    scene = case.node.route_scene()
    fixture = CollisionObject(id='static_printer')
    scene.world.collision_objects = [fixture]
    tool = AttachedCollisionObject(link_name='right_tcp', object=CollisionObject(id='tool_asset'))
    scene.robot_state.attached_collision_objects.append(tool)
    before = deepcopy(scene)
    def forbidden_fetch(*args):
        raise AssertionError('Release preparation must use its existing scene')
    case.node.pick_service = forbidden_fetch
    result = PlaceMixin.released_scene(case.node, scene.robot_state, np.eye(4), [.25,-.3,.083],
                                      scene_override=scene)
    assert result.world.collision_objects[0] is fixture
    assert result.robot_state.attached_collision_objects[0] is tool
    assert result.robot_state is not scene.robot_state
    assert result.allowed_collision_matrix is not scene.allowed_collision_matrix
    assert scene == before


@pytest.mark.parametrize('side', ['right', 'left'])
def test_regrasp_uses_calibrated_attachment_without_scale_settlement_offset(runtime, side):
    case = runtime(side)
    run_weigh_transfer(case.node, case.job)
    scale_object = case.released[0].world.collision_objects[-1]
    world = matrix(scale_object.pose) @ matrix(scale_object.primitive_poses[0])
    attachment, = case.attached
    relative = matrix(attachment.object.pose) @ matrix(attachment.object.primitive_poses[0])
    regrasp = case.planned['placements'][0]['scale']['regrasp']
    original = matrix(case.initial.pose) @ matrix(case.initial.primitive_poses[0])
    # The two 5 mm UTM corrections lower the TCP by 10 mm in total.
    calibration = np.eye(4)
    calibration[2,3] = .010
    np.testing.assert_allclose(relative, original @ calibration, atol=1e-12)
    expected_world = regrasp @ relative
    # The open specimen remains on the pan during weighing. Reclosing uses
    # the explicitly calibrated grasp, not an inferred drop onto the scale.
    assert expected_world[2,3] - world[2,3] == pytest.approx(.005 + .010 - .00001)
    candidate_pose = case.planned['candidates'][0]['scale_regrasp_pose']
    np.testing.assert_allclose(candidate_pose['position'], expected_world[:3,3], atol=1e-12)
    assert world[2, 3] == pytest.approx(.10301)
    assert attachment.object.primitives == case.initial.primitives
    assert attachment.link_name == side+'_tcp'
    assert case.release_inputs[1] == attachment
    assert case.events.index(('scale', 'read')) < case.events.index(('scene', 'attach'))
    assert case.job['weight_g'] == 12.3 and case.job['home_reached']


@pytest.mark.parametrize('side', ['right', 'left'])
def test_regrasp_legacy_5mm_profile(runtime, side, monkeypatch):
    import scale_transfer_geometry
    monkeypatch.setattr(scale_transfer_geometry, 'UTM_REGRASP_TCP_Z_CORRECTION_M', -.005)
    case = runtime(side)
    run_weigh_transfer(case.node, case.job)
    scale_object = case.released[0].world.collision_objects[-1]
    world = matrix(scale_object.pose) @ matrix(scale_object.primitive_poses[0])
    attachment, = case.attached
    relative = matrix(attachment.object.pose) @ matrix(attachment.object.primitive_poses[0])
    regrasp = case.planned['placements'][0]['scale']['regrasp']
    original = matrix(case.initial.pose) @ matrix(case.initial.primitive_poses[0])
    calibration = np.eye(4); calibration[2,3] = .005
    np.testing.assert_allclose(relative, original @ calibration, atol=1e-12)
    expected_world = regrasp @ relative
    # The open specimen remains on the pan during weighing. Reclosing uses
    # the explicitly calibrated grasp, not an inferred drop onto the scale.
    assert expected_world[2,3] - world[2,3] == pytest.approx(.005 + .005 - .00001)
    candidate_pose = case.planned['candidates'][0]['scale_regrasp_pose']
    np.testing.assert_allclose(candidate_pose['position'], expected_world[:3,3], atol=1e-12)
    assert world[2, 3] == pytest.approx(.10301)
    assert attachment.object.primitives == case.initial.primitives
    assert attachment.link_name == side+'_tcp'
    assert case.release_inputs[1] == attachment
    assert case.events.index(('scale', 'read')) < case.events.index(('scene', 'attach'))
    assert case.job['weight_g'] == 12.3 and case.job['home_reached']


@pytest.mark.parametrize('side',['left','right'])
def test_measurement_failure_continues_to_utm_and_home_without_inventing_weight(runtime,side):
    case = runtime(side,measurement_error=True)
    run_weigh_transfer(case.node, case.job)
    assert case.events.count(('lease', 'finish')) == 1
    assert ('move', 'carry') in case.events and ('move', 'home') in case.events
    assert not any(event[0] == 'recovery_home' for event in case.events)
    assert case.job['specimen_state'] == 'on_utm' and case.job['weight_g'] is None
    assert case.job['measurement_state'] == 'unavailable'
    assert case.job['measurement_error'] == 'No scale response'
    assert case.job['measurement_at'] > 0


@pytest.mark.parametrize('side',['left','right'])
def test_weighing_only_opens_and_closes_without_an_arm_trajectory(runtime,side):
    case = runtime(side)
    run_weigh_transfer(case.node, case.job)
    opened = case.events.index(('gripper', True))
    closed = case.events.index(('gripper', False))
    assert not any(event[0] == 'move' for event in case.events[opened:closed])

@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('measurement_error',[False,True])
def test_weigh_route_never_refetches_scene_after_motion_starts(runtime,side,measurement_error):
    case=runtime(side,measurement_error=measurement_error,lift_for_weigh=True)
    read_scene=case.node.route_scene;updates=[]
    def scene_before_motion_only():
        assert not any(e[0]=='move' for e in case.events), 'Full scene fetch in a running route'
        return read_scene()
    case.node.route_scene=scene_before_motion_only
    def apply(client,request):
        assert client is case.node.pick_apply
        updates.append(deepcopy(request.scene));return NS(success=True)
    case.node.pick_service=apply
    run_weigh_transfer(case.node,case.job)
    opened=case.events.index(('gripper',True));measured=case.events.index(('scale','read'))
    closed=case.events.index(('gripper',False))
    assert opened < case.events.index(('move','scale_retreat')) < measured
    assert measured < case.events.index(('move','scale_regrasp')) < closed
    assert case.job['home_reached'] and case.job['specimen_state']=='on_utm'
    assert len(updates)==2
    from rebot_vr_mock.gripper_assets import contact_names
    for update in updates:
        assert update.is_diff and update.robot_state.is_diff
        assert not update.world.collision_objects and not update.robot_state.attached_collision_objects
        acm=update.allowed_collision_matrix;i=acm.entry_names.index('grasp_search_specimen')
        assert all(acm.entry_values[i].enabled[acm.entry_names.index(n)] for n in contact_names((side,),fingers_only=True))
    first,last=[u.allowed_collision_matrix for u in updates]
    support='cas_scale_pan'
    assert first.entry_values[first.entry_names.index('grasp_search_specimen')].enabled[first.entry_names.index(support)]
    assert not last.entry_values[last.entry_names.index('grasp_search_specimen')].enabled[last.entry_names.index(support)]


def test_cancel_during_measurement_is_not_treated_as_a_scale_failure(runtime, monkeypatch):
    case = runtime()
    def cancelled(*args, **kwargs):
        raise RuntimeError('Operation cancelled')
    monkeypatch.setattr('scale_weigh.collect_stable_weight', cancelled)
    with pytest.raises(RuntimeError, match='Operation cancelled'):
        run_weigh_transfer(case.node, case.job)
    assert ('move', 'carry') not in case.events


@pytest.mark.parametrize('side',['left','right'])
def test_changed_connected_route_does_not_start_another_search_while_holding(runtime,monkeypatch,side):
    from mtc_continuation import continuation_key
    case=runtime(side);case.job.update(run_id='execution',node_id='continuation')
    prepared=run_weigh_transfer(case.node,dict(case.job),scene_override=case.node.route_scene(),plan_only=True)
    prepared['relative'][0,3]+=.05
    case.node.prepared_continuations={continuation_key(case.job):prepared}
    def forbidden(*args,**kwargs):raise AssertionError('Mid-cycle planning is forbidden')
    monkeypatch.setattr('graspnet_mtc_pick.plan_segments',forbidden)
    monkeypatch.setattr('mtc_weigh_transfer.reference_frames',forbidden)
    with pytest.raises(RuntimeError,match='Preplanned continuation changed'):
        run_weigh_transfer(case.node,case.job)
    assert case.events==[]


@pytest.mark.parametrize("side", ["left", "right"])
def test_connected_search_has_fallback_ik_seed_and_altitude(runtime, side):
    case = runtime(side, operation='run')
    run_weigh_transfer(case.node,case.job,scene_override=case.node.route_scene(),plan_only=True)
    heights = set()
    for c in case.planned['candidates']:
        assert c['scale_front_seed'] == c['scale_carry_seed']
        heights.add(round(c['scale_carry']['position'][2]-c['scale_place']['position'][2],3))
    assert heights=={.033,.055}
    assert not case.events


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('handoff',['none','armed','late','stopped'])
def test_bed_route_uses_measured_attachment_and_no_scale_or_replan(runtime, monkeypatch, side, handoff):
    from rebot_tasks.mtc_spec import HELD_PLACE_STEPS
    from mtc_continuation import continuation_key

    data = runtime(side)
    job, node = data.job, data.node
    job.update(run_id='this-run', node_id='bed', destination='printer_'+side, source='held')
    bed = Region(.84, .23 if side=='left' else -.23, .12, .256, surface=job['destination'], z=.105, depth=.256)
    old=node.read_search_surface
    node.read_search_surface=lambda name:(bed,1) if name==bed.surface else old(name)
    node.make_scale_reader=lambda:pytest.fail('Reset must not open a scale session')
    steps=[dict(id=f'p{i}',name=step[0],**(dict(action=step[0]) if len(step)==1 else
           dict(target=step[0],solver=step[1]))) for i,step in enumerate(HELD_PLACE_STEPS)]
    job['mtc'].update(grasp_profile='held_place',placement_radius_mm=30)
    job['mtc']['branches'][0]['stages']=steps
    prepared=run_weigh_transfer(node,dict(job),scene_override=node.route_scene(),plan_only=True)
    assert not data.events
    node.prepared_continuations={continuation_key(job):prepared}
    monkeypatch.setattr('graspnet_mtc_pick.plan_segments',lambda *args,**kwargs:pytest.fail('Unexpected replan'))
    # Resolve the branch deterministically without touching the live console.
    import threading
    solved = threading.Event()
    view = dict(frame='ax4lab_printer_'+side+'_fixed')
    def alternative(owner, run_id, released, retreat):
        assert run_id == 'this-run' and retreat.name == 'exit'
        solution = view, [NS(name=k, joint_trajectory=JointTrajectory()) for k in ('view','view-home')]
        solved.set()
        return solution if handoff!='none' else None
    monkeypatch.setattr('mtc_bed_place.plan_camera_return', alternative)
    def ready(run_id, **options):
        if handoff=='late' or (handoff=='stopped' and ('move','view') in data.events):
            return None
        return view
    monkeypatch.setattr('mtc_bed_place.next_view', ready)
    original = node.pick_run_trajectory
    def move(path, *, for_capture=False, **options):
        if path.name == 'retreat':
            assert solved.wait(1)
        assert for_capture == (path.name == 'view')
        return original(path, **options)
    node.pick_run_trajectory=move
    run_weigh_transfer(node,job)
    assert job['home_reached']==(handoff!='armed') and job['specimen_state']=='on_bed' and not job['held']
    assert 'weight_g' not in job and len(data.released)==1
    point=job['bed_point_m']
    assert 0 < np.linalg.norm(np.subtract(point[:2],[bed.x,bed.y])) <= .030
    # The shared release scene adds 10 micrometres for coplanar FCL faces.
    assert point[2]==bed.z and np.allclose(node.specimen_world[:3,3],np.add(point,[0,0,.02001]))
    assert [e for e in data.events if e[0]=='gripper']==[('gripper',True)]
    finish = {'armed':['view'], 'stopped':['view','view-home']}.get(handoff,['home'])
    assert [e[1] for e in data.events if e[0]=='move']==['carry','hover','place','retreat','exit',*finish]
