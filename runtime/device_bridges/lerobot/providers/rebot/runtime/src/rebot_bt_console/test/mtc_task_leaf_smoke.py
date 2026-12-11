"""Run standalone MoveIt Task Constructor graphs on an isolated two-arm robot."""
import base64
import copy
import json
import time
import math
import unittest

from moveit_task_constructor_msgs.msg import Solution
from geometry_msgs.msg import Pose
from shape_msgs.msg import SolidPrimitive
from moveit_msgs.msg import CollisionObject, DisplayTrajectory
from sensor_msgs.msg import JointState
from std_srvs.srv import Trigger

from grasp_planning_smoke import candidate, fixture_robot
from planning_adapter_smoke import PlanningAdapterFixture


def stage(id, kind, **params):
    return dict(id=id, type=kind, name=id, params=params)


def make_spec(stages, edges=None, *, group='left_arm'):
    if edges is None:
        edges = [{'from': a['id'], 'to': b['id']} for a, b in zip(stages, stages[1:])]
    return dict(group=group, nodes=stages, edges=edges)


def container(id, kind, children, *, edges=None, **params):
    node = stage(id, kind, **params)
    if edges is None:
        edges = ([{'from': a['id'], 'to': b['id']} for a, b in zip(children, children[1:])]
                 if kind == 'SerialContainer' else [])
    node['children'] = dict(nodes=children, edges=edges)
    return node


def expanded_fixture_robot():
    urdf, srdf, joints, extra = fixture_robot()
    for arm in ('left', 'right'):
        for i in (1, 2):
            joint, link = f'{arm}_gripper_joint{i}', f'{arm}_finger{i}'
            urdf = urdf.replace('</robot>', f'<link name="{link}"/>'
                f'<joint name="{joint}" type="prismatic"><parent link="{arm}_tcp"/><child link="{link}"/>'
                '<axis xyz="0 1 0"/><limit lower="0" upper="0.04" velocity="0.1" effort="10"/></joint></robot>')
            joints.append(joint)
        gripper = f'{arm}_gripper'
        srdf = srdf.replace('</robot>', f'<group name="{gripper}">'
            + ''.join(f'<joint name="{gripper}_joint{i}"/>' for i in (1, 2)) + '</group>'
            + ''.join(f'<group_state name="{state}" group="{gripper}">'
                      + ''.join(f'<joint name="{gripper}_joint{i}" value="{value}"/>' for i in (1, 2))
                      + '</group_state>' for state, value in [('closed', 0), ('open', .04)])
            + f'<end_effector name="{gripper}" group="{gripper}" parent_link="{arm}_tcp" parent_group="{arm}_arm"/>'
            + f'<group_state name="test_pose" group="{arm}_arm">'
            + ''.join(f'<joint name="{arm}_joint{i}" value="{.14 if i == 1 else 0}"/>' for i in range(1, 7))
            + '</group_state></robot>')
    return urdf, srdf, joints, extra


def leaf(spec, **ports):
    payload = base64.urlsafe_b64encode(json.dumps(spec).encode()).decode().rstrip('=')
    attributes = ''.join(f' {name}="{value}"' for name, value in ports.items())
    return f'<MtcTask name="native" mtc_task_spec="{payload}"{attributes}/>'


def wait_until(condition):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.02)
    raise AssertionError('Runtime did not reach expected state')


class NativeMtcTask(PlanningAdapterFixture):
    urdf, srdf, joints, extra_parameters = expanded_fixture_robot()
    positions = [.04] + [0.] * (len(joints) - 1)

    def setUp(self):
        self.requests = []
        self.candidate_override = {}
        self.world_objects = []
        super().setUp()
        self.detection_services = [
            self.node.create_service(
                Trigger, f'/grasp_search/{arm}/mtc_detect/{backend}',
                lambda req, res, arm=arm, backend=backend: self.detect(res, arm, backend),
            )
            for arm in ('left', 'right')
            for backend in ('graspnet', 'yolo_obb', 'yolo_foundationpose')
        ]

    def detect(self, response, arm, backend):
        self.requests.append((arm, backend))
        y = .3 if arm == 'left' else -.3
        choices = [candidate(7, .12, .15, y), candidate(8, .06, .09, y)]
        payload = {'arm': arm, 'frame': 'world', 'backend': backend, 'captured_at': time.time(),
                   'run_id': 'visual-capture', 'candidates': choices, **choices[0]}
        response.success = True
        response.message = json.dumps(payload | self.candidate_override)
        return response

    def scene_response(self, request, response):
        self.requests.append('scene')
        result = super().scene_response(request, response)
        result.scene.robot_state.joint_state.position = [0.] * len(self.joints)
        result.scene.world.collision_objects = self.world_objects
        return result

    def run_task(self, stages, label, *, group='left_arm', status=4):
        handle = self.tree_goal(leaf(make_spec(stages, group=group)), label)
        self.assertTrue(handle.accepted, self.metadata())
        result = self.wait(handle.get_result_async(), timeout=35)
        self.assertEqual(result.status, status, result.result.return_message)
        return result.result.return_message

    def run_native(self, nodes, name, *, group='left_arm'):
        handle = self.tree_goal(leaf(make_spec(nodes, group=group), operation='run'), name)
        self.assertTrue(handle.accepted, self.metadata())
        result = self.wait(handle.get_result_async(), timeout=40)
        self.assertEqual(result.status, 4, result.result.return_message)
        return self.native_solutions[-1]

    def object_fixture(self, x=.12, z=.05):
        obj = CollisionObject(id='payload', operation=CollisionObject.ADD)
        obj.header.frame_id = 'world'
        obj.pose.position.x, obj.pose.position.y, obj.pose.position.z = x, .3, z
        obj.pose.orientation.w = 1.
        pose = Pose()
        pose.orientation.w = 1.
        obj.primitive_poses = [pose]
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.01] * 3)]
        self.world_objects = [obj]
        return obj

    def test_native_preview_cleanup_keeps_legacy_ompl_planner_alive(self):
        # A completed native graph disposes its preview. The next legacy leaf
        # must still be able to use the preloaded pipeline and its log handler.
        service = self.node.create_service(
            Trigger, '/grasp_search/left/mtc_candidate',
            lambda req, res: self.detect(res, 'left', 'graspnet'))
        self.addCleanup(self.node.destroy_service, service)
        self.run_native([
            stage('current', 'FixedState', state='current'),
            stage('move', 'MoveTo', pose='test_pose', solver='ompl'),
        ], 'native-before-legacy')
        wait_until(lambda: not self.metadata().get('busy'))
        handle = self.tree_goal(
            '<GraspCandidate name="legacy" group="left_arm" mode="plan" '
            'strategy="selected" velocity="0.2" acceleration="0.2"/>',
            'legacy-after-native')
        self.assertTrue(handle.accepted, self.metadata())
        result = self.wait(handle.get_result_async(), timeout=15)
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertIsNone(self.process.poll())
        self.assertEqual(len(self.native_solutions), 1)  # Legacy request was plan-only.
        # A freed OMPL log handler can appear usable until its allocation is
        # reused. Also verify that native graphs never install a second owner.
        self.log.flush()
        self.log.seek(0)
        self.assertEqual(self.log.read().count("Successfully loaded planner 'OMPL'"), 1)

    def test_native_nested_containers_current_state_merger_and_calibrated_grippers(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        solution = self.run_native([container('workflow', 'SerialContainer', [
            stage('current', 'CurrentState'),
            container('alternatives', 'Alternatives', [
                container('nested', 'SerialContainer', [stage('first', 'MoveTo', pose='test_pose', group='left_arm', solver='joint')]),
                stage('second', 'MoveTo', pose='test_pose', group='left_arm', solver='joint'),
            ]),
            container('fallbacks', 'Fallbacks', [
                stage('blocked', 'MoveRelative', frame='world', axis='x', distance_m=.9, group='left_arm'),
                stage('fallback', 'MoveRelative', frame='world', axis='x', distance_m=-.02, group='left_arm'),
            ]),
            container('merge', 'Merger', [
                stage('left', 'MoveTo', pose='test_pose', group='left_arm', solver='joint'),
                stage('right', 'MoveTo', pose='test_pose', group='right_arm', solver='joint'),
            ]),
            stage('open', 'MoveTo', pose='open', group='left_gripper', solver='joint'),
            stage('close', 'MoveTo', pose='closed', group='left_gripper', solver='joint'),
        ])], 'nested-all', group='both_arms')
        paths = [p.trajectory.joint_trajectory for p in solution.sub_trajectory if p.trajectory.joint_trajectory.points]
        self.assertEqual(len(paths), 5)
        for path in paths:
            times = [point.time_from_start.sec * 10**9 + point.time_from_start.nanosec for point in path.points]
            self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
        self.assertAlmostEqual(paths[0].points[0].positions[paths[0].joint_names.index('left_joint1')], .04)
        self.assertEqual(set(paths[2].joint_names), {f'{arm}_joint{i}' for arm in ('left', 'right') for i in range(1, 7)})
        self.assertEqual(set(paths[-1].joint_names), {'left_gripper_joint1', 'left_gripper_joint2'})
        self.assertAlmostEqual(paths[-2].points[-1].positions[0], .04)
        self.assertAlmostEqual(paths[-1].points[-1].positions[0], 0.)

    def test_native_generate_pose_with_compute_ik_monitor_and_execute(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        solution = self.run_native([
            stage('current', 'CurrentState'),
            stage('connect', 'Connect', solver='joint'),
            container('ik', 'ComputeIK', [stage('pose', 'GeneratePose', frame='world',
                      xyz_m=[.1, .3, 0.], quaternion_xyzw=[0., 0., 0., 1.], monitor='current')],
                      group='left_arm', eef='left_gripper', ik_frame='left_tcp', max_solutions=2,
                      min_solution_distance=0., timeout=1.),
        ], 'pose-ik')
        paths = [p.trajectory.joint_trajectory for p in solution.sub_trajectory if p.trajectory.joint_trajectory.points]
        self.assertTrue(paths)
        self.assertAlmostEqual(paths[-1].points[-1].positions[paths[-1].joint_names.index('left_joint1')], .1, places=3)

    def test_authored_scene_edits_attach_move_detach_preserve_only_selected_changes(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        payload = self.object_fixture()
        unrelated = copy.deepcopy(payload)
        unrelated.id, unrelated.pose.position.x = 'unrelated', .8
        self.world_objects.append(unrelated)
        solution = self.run_native([
            stage('current', 'FixedState', state='current'),
            stage('allow', 'ModifyPlanningScene', operation='allow_collision', object='payload', link='', links=['left_tcp']),
            stage('attach', 'ModifyPlanningScene', operation='attach', object='payload', link='left_tcp', links=[]),
            stage('move', 'MoveTo', object='payload', xyz_m=[.02, 0., -.05],
                  quaternion_xyzw=[0., 0., 0., 1.], solver='ompl',
                  keepouts=[dict(object='payload', xyz_m=[0., 0., .3], size_m=[.02] * 3)]),
            stage('detach', 'ModifyPlanningScene', operation='detach', object='payload', link='left_tcp', links=[]),
            stage('forbid', 'ModifyPlanningScene', operation='forbid_collision', object='payload', link='', links=['left_tcp']),
        ], 'scene-lifecycle')
        attached = [o for p in solution.sub_trajectory for o in p.scene_diff.robot_state.attached_collision_objects]
        self.assertEqual([o.object.operation for o in attached], [CollisionObject.ADD, CollisionObject.REMOVE])
        self.assertTrue(all(o.object.id == 'payload' and o.link_name == 'left_tcp' for o in attached))
        objects = [o for p in solution.sub_trajectory for o in p.scene_diff.world.collision_objects]
        self.assertEqual({o.id for o in objects}, {'payload'})
        detached = [o for o in objects if o.operation == CollisionObject.ADD]
        self.assertEqual(len(detached), 1)
        self.assertAlmostEqual(detached[0].pose.position.x, .22, places=3)
        matrices = [p.scene_diff.allowed_collision_matrix for p in solution.sub_trajectory
                    if p.scene_diff.allowed_collision_matrix.entry_names]
        self.assertEqual(len(matrices), 2)
        for matrix, allowed in zip(matrices, (True, False)):
            self.assertEqual(matrix.entry_values[matrix.entry_names.index('payload')].enabled[matrix.entry_names.index('left_tcp')], allowed)
        for diff in [solution.start_scene, *(p.scene_diff for p in solution.sub_trajectory)]:
            self.assertTrue(diff.is_diff and diff.robot_state.is_diff)
            self.assertFalse(diff.robot_state.joint_state.name)
            self.assertFalse(any(n.startswith('__mtc_private_keepout_') for n in diff.allowed_collision_matrix.default_entry_names))

    def test_native_grasp_and_place_generators_monitor_authored_attachment(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        self.object_fixture(x=.12, z=0.)
        ik = dict(group='left_arm', eef='left_gripper', ik_frame='left_tcp', max_solutions=2,
                  min_solution_distance=0., timeout=1.)
        solution = self.run_native([
            stage('current', 'CurrentState'),
            stage('open', 'MoveTo', pose='open', group='left_gripper', solver='joint'),
            stage('allow', 'ModifyPlanningScene', operation='allow_collision', object='payload', link='', links=['left_tcp']),
            stage('connect_pick', 'Connect', solver='joint'),
            container('grasp_ik', 'ComputeIK', [stage('grasp', 'GenerateGraspPose', object='payload',
                eef='left_gripper', pregrasp='open', grasp='closed', angle_delta=math.pi, monitor='allow')], **ik),
            stage('close', 'MoveTo', pose='closed', group='left_gripper', solver='joint'),
            stage('attach', 'ModifyPlanningScene', operation='attach', object='payload', link='left_tcp', links=[]),
            stage('connect_place', 'Connect', solver='joint'),
            container('place_ik', 'ComputeIK', [stage('place', 'GeneratePlacePose', object='payload', frame='world',
                xyz_m=[.2, .3, 0.], quaternion_xyzw=[0., 0., 0., 1.], monitor='attach')], **ik),
            stage('release', 'MoveTo', pose='open', group='left_gripper', solver='joint'),
            stage('detach', 'ModifyPlanningScene', operation='detach', object='payload', link='left_tcp', links=[]),
        ], 'grasp-place')
        paths = [p.trajectory.joint_trajectory for p in solution.sub_trajectory if p.trajectory.joint_trajectory.points]
        arm_paths = [p for p in paths if 'left_joint1' in p.joint_names]
        self.assertEqual(len(arm_paths), 2)
        self.assertAlmostEqual(arm_paths[0].points[-1].positions[arm_paths[0].joint_names.index('left_joint1')], .12, places=3)
        self.assertAlmostEqual(arm_paths[1].points[-1].positions[arm_paths[1].joint_names.index('left_joint1')], .2, places=3)
        attached = [o for p in solution.sub_trajectory for o in p.scene_diff.robot_state.attached_collision_objects]
        self.assertEqual([o.object.operation for o in attached], [CollisionObject.ADD, CollisionObject.REMOVE])

    def test_run_dispatches_authored_segments_and_preserves_plan_default(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        stages = [stage('measured', 'FixedState', state='current'),
                  stage('named', 'MoveTo', pose='test_pose', solver='joint'),
                  stage('retreat', 'MoveRelative', frame='tool', axis='x', distance_m=-.02)]
        spec = make_spec(stages)
        preview = self.tree_goal(leaf(spec), 'default-plan')
        self.assertTrue(preview.accepted)
        self.assertEqual(self.wait(preview.get_result_async()).status, 4)
        self.assertFalse(self.native_solutions)
        self.target_positions = [.041] + list(self.positions[1:])
        time.sleep(.15)
        self.behavior = 'cancel_delayed'
        run = self.tree_goal(leaf(spec, operation='run', velocity='.2', acceleration='.2'), 'authored-run')
        self.assertTrue(run.accepted)
        self.assertTrue(self.native_started.wait(8))
        solution, = self.native_solutions
        paths = [part.trajectory.joint_trajectory for part in solution.sub_trajectory
                 if part.trajectory.joint_trajectory.points]
        self.assertEqual(len(paths), 2)
        for path, start, end in zip(paths, (.041, .14), (.14, .12)):
            joint = path.joint_names.index('left_joint1')
            self.assertAlmostEqual(path.points[0].positions[joint], start, places=4)
            self.assertAlmostEqual(path.points[-1].positions[joint], end, places=3)
        self.assertTrue(all(part.scene_diff.is_diff and part.scene_diff.robot_state.is_diff
                            for part in solution.sub_trajectory))
        self.wait(run.cancel_goal_async())
        self.assertTrue(self.native_canceled.wait(3))
        self.assertEqual(self.wait(run.get_result_async()).status, 5)
        self.assertFalse(self.tree_goal(leaf(make_spec([stage('pose', 'FixedState', state='test_pose'),
                                                       stages[1]]), operation='run'), 'synthetic-start').accepted)
        self.target_positions = [.07] + list(self.positions[1:])
        time.sleep(.15)
        self.behavior = 'success'
        retained = self.tree_goal(leaf(spec, operation='run'), 'retained-start')
        self.assertTrue(retained.accepted)
        completed = self.wait(retained.get_result_async())
        self.assertEqual(completed.status, 4, completed.result.return_message)
        self.assertEqual(len(self.native_solutions), 2)
        paths = [part.trajectory.joint_trajectory for part in self.native_solutions[-1].sub_trajectory
                 if part.trajectory.joint_trajectory.points]
        self.assertAlmostEqual(paths[0].points[0].positions[paths[0].joint_names.index('left_joint1')], .07)
        self.publish_measured = False
        wait_until(lambda: not self.metadata()['native_plan_ready'])
        self.assertFalse(self.tree_goal(leaf(spec, operation='run'), 'stale-run').accepted)

    def test_inactive_gripper_encoder_overshoot_does_not_block_arm_execution(self):
        # Real open feedback was 50.0049 mm against a 50 mm command limit.
        # Keep that observation intact while moving only the opposite arm.
        self.positions = list(self.positions)
        for i in (1, 2):
            self.positions[self.joints.index(f'left_gripper_joint{i}')] = .0401
        time.sleep(.15)
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        for kind in ('CurrentState', 'FixedState'):
            start = stage('current', kind, **({'state': 'current'} if kind == 'FixedState' else {}))
            self.run_native([start, stage('goal', 'MoveTo', pose='test_pose', solver='joint')],
                            f'inactive-finger-{kind}', group='right_arm')
        self.assertEqual(len(self.native_solutions), 2)

    def test_commanded_arm_outside_bounds_remains_blocked(self):
        self.positions = list(self.positions)
        self.positions[self.joints.index('right_joint1')] = 1.001
        self.target_positions = list(self.positions)
        time.sleep(.15)
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        spec = make_spec([stage('current', 'CurrentState'),
                          stage('goal', 'MoveTo', pose='test_pose', solver='joint')], group='right_arm')
        handle = self.tree_goal(leaf(spec, operation='run'), 'moving-arm-outside-bounds')
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 6)
        self.assertIn('Start state is out of bounds', result.result.return_message)
        self.assertFalse(self.native_solutions)

    def test_gripper_closes_from_small_open_stop_measurement_overshoot(self):
        self.positions = list(self.positions)
        for i in (1, 2):
            self.positions[self.joints.index(f'left_gripper_joint{i}')] = .0401
        time.sleep(.15)
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        self.run_native([stage('current', 'CurrentState'),
                         stage('close', 'MoveTo', pose='closed', group='left_gripper', solver='joint')],
                        'close-noisy-open-stop')

    def test_real_mtc_planning_without_motor_or_transfer_worker(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        self.assertFalse(self.metadata()['plan_ready'])
        self.owner_enabled = False
        wait_until(lambda: not self.metadata()['ready'])
        self.assertTrue(self.metadata()['native_plan_ready'])
        mixed = ('<Sequence name="mixed">' + leaf(make_spec([stage('start', 'FixedState', state='current')]))
                 + '<RebotGripper name="grip" arm="left" command="open"/></Sequence>')
        self.assertFalse(self.tree_goal(mixed, 'mixed').accepted)
        solutions = []
        sub = self.node.create_subscription(Solution, '/solution', solutions.append, 10)
        try:
            self.run_task([
                stage('start', 'FixedState', state='current'),
                stage('named', 'MoveTo', pose='test_pose', solver='joint'),
                stage('relative', 'MoveRelative', frame='tool', axis='x', distance_m=-.02),
            ], 'propagate')
            wait_until(lambda: solutions)
            result = solutions[-1]
            start = result.start_scene.robot_state.joint_state
            self.assertAlmostEqual(start.position[start.name.index('left_joint1')], .04)
            trajectory = [item.trajectory.joint_trajectory for item in result.sub_trajectory
                          if item.trajectory.joint_trajectory.points]
            self.assertEqual(len(trajectory), 2)
            self.assertAlmostEqual(trajectory[-1].points[-1].positions[0], .12, places=3)
            self.run_task([
                stage('start', 'FixedState', state='current'),
                stage('connect', 'Connect', solver='ompl'),
                stage('goal', 'FixedState', state='test_pose'),
            ], 'connect')
            self.assertFalse(self.native_solutions)
        finally:
            self.node.destroy_subscription(sub)

    def test_visual_move_to_plans_the_selected_tcp_poses_from_one_capture(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        solutions = []
        sub = self.node.create_subscription(Solution, '/solution', solutions.append, 10)
        try:
            for arm, backend in [('left', 'yolo_obb'), ('right', 'yolo_foundationpose'), ('left', 'graspnet')]:
                with self.subTest(arm=arm, backend=backend):
                    self.requests.clear()
                    solutions.clear()
                    self.run_task([
                        stage('start', 'FixedState', state='current'),
                        stage('pregrasp', 'MoveTo', backend=backend, target='pregrasp', solver='ompl'),
                        stage('grasp', 'MoveTo', backend=backend, target='grasp', solver='cartesian'),
                    ], f'visual-{arm}', group=f'{arm}_arm')
                    wait_until(lambda: solutions)
                    self.assertEqual(self.requests, [(arm, backend), 'scene'])
                    trajectories = [part.trajectory.joint_trajectory for part in solutions[-1].sub_trajectory
                                    if part.trajectory.joint_trajectory.points]
                    self.assertEqual(len(trajectories), 2)
                    for path, position in zip(trajectories, [.12, .15]):
                        joint = path.joint_names.index(f'{arm}_joint1')
                        self.assertAlmostEqual(path.points[-1].positions[joint], position, places=3)
            self.assertFalse(self.native_solutions)
        finally:
            self.node.destroy_subscription(sub)

    def test_scene_move_to_uses_object_frame_and_task_wide_private_keepouts(self):
        q = math.sqrt(.5)
        fixture = CollisionObject(id='fixture', operation=CollisionObject.ADD)
        fixture.header.frame_id = 'world'
        fixture.pose.position.x, fixture.pose.position.y = .12, .24
        fixture.pose.orientation.z, fixture.pose.orientation.w = q, q
        # The CAD origin differs from the first shape's center.
        shape_pose = Pose()
        shape_pose.position.x, shape_pose.orientation.w = 1., 1.
        fixture.primitive_poses = [shape_pose]
        fixture.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.01] * 3)]
        self.world_objects = [fixture]
        start = stage('current', 'FixedState', state='current')
        box = dict(object='fixture', xyz_m=[0., 0., .3], size_m=[.05] * 3)
        params = dict(object='fixture', xyz_m=[.06, 0., 0.], quaternion_xyzw=[0., 0., -q, q],
                      keepouts=[box], solver='ompl')
        def plan(fields, name, status=4):
            return self.run_task([start, stage('view', 'MoveTo', **fields)], name, status=status)
        previews = []
        sub = self.node.create_subscription(DisplayTrajectory, '/display_planned_path', previews.append, 10)
        try:
            plan(params, 'scene-view')
            wait_until(lambda: previews)
            path = previews[-1].trajectory[-1].joint_trajectory
            self.assertAlmostEqual(path.points[-1].positions[path.joint_names.index('left_joint1')], .12, places=3)
            self.assertAlmostEqual(path.points[-1].positions[path.joint_names.index('left_joint2')], 0., places=3)
            self.assertAlmostEqual(path.points[-1].positions[path.joint_names.index('left_joint6')], 0., places=3)
            # This rotated, object-relative box contains the inactive right TCP at (0,-.3,0).
            blocked = plan(params | {'keepouts': [box | {'xyz_m': [-.54, .12, 0.]}]}, 'guarded', status=6)
            self.assertIn('intersects an MTC keepout', blocked)
            self.assertIn('Missing MTC scene object', plan(params | {'object': 'absent'}, 'no-goal', status=6))
            self.assertIn('Missing MTC scene object', plan(params | {'keepouts': [box | {'object': 'absent'}]},
                                                          'no-guard', status=6))
            plan(params | {'keepouts': []}, 'clear-again')
            self.assertFalse(self.native_solutions)
        finally:
            self.node.destroy_subscription(sub)

    def test_run_keeps_guard_private_and_dispatches_without_duplicate_scene_fetch(self):
        fixture = CollisionObject(id='fixture', operation=CollisionObject.ADD)
        fixture.header.frame_id = 'world'
        fixture.pose.position.x, fixture.pose.position.y, fixture.pose.orientation.w = .12, .3, 1.
        shape_pose = Pose()
        shape_pose.position.z, shape_pose.orientation.w = 1., 1.
        fixture.primitive_poses = [shape_pose]
        fixture.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.01] * 3)]
        self.world_objects = [fixture]
        spec = make_spec([
            stage('current', 'FixedState', state='current'),
            stage('view', 'MoveTo', object='fixture', xyz_m=[0., 0., 0.], quaternion_xyzw=[0., 0., 0., 1.],
                  solver='ompl', keepouts=[dict(object='fixture', xyz_m=[0., 0., .3], size_m=[.05] * 3)]),
        ])
        self.assertTrue(self.tree_goal(leaf(spec, operation='run'), 'scene-run').accepted)
        self.assertTrue(self.native_started.wait(8))
        wait_until(lambda: not self.metadata()['busy'])
        solution, = self.native_solutions
        paths = [part.trajectory.joint_trajectory for part in solution.sub_trajectory
                 if part.trajectory.joint_trajectory.points]
        self.assertEqual(len(paths), 1)
        self.assertAlmostEqual(paths[0].points[-1].positions[paths[0].joint_names.index('left_joint1')], .12, places=3)
        for scene in [solution.start_scene, *(part.scene_diff for part in solution.sub_trajectory)]:
            self.assertTrue(scene.is_diff and scene.robot_state.is_diff)
            self.assertFalse(scene.world.collision_objects)
            self.assertFalse(scene.robot_state.attached_collision_objects)
            self.assertFalse(scene.allowed_collision_matrix.entry_names)
        self.assertEqual(self.requests.count('scene'), 1)

    def test_invalid_scene_targets_are_rejected_before_contacting_scene_services(self):
        start = stage('start', 'FixedState', state='current')
        goal = dict(object='fixture', xyz_m=[0., 0., 0.], quaternion_xyzw=[0., 0., 0., 1.],
                    solver='ompl', keepouts=[])
        box = dict(object='fixture', xyz_m=[0., 0., 0.], size_m=[.1, .1, .1])
        self.requests.clear()
        for i, invalid in enumerate((
            {'xyz_m': [0, 0]}, {'xyz_m': [True, 0, 0]}, {'xyz_m': [11, 0, 0]},
            {'quaternion_xyzw': [0, 0, 0, 0]}, {'solver': 'cartesian'}, {'object': 'unknown/frame'},
            {'keepouts': [box | {'size_m': [0, .5, 1]}]}, {'keepouts': [box] * 17},
        )):
            task = make_spec([start, stage('view', 'MoveTo', **(goal | invalid))])
            self.assertFalse(self.tree_goal(leaf(task), f'invalid-scene-{i}').accepted)
        self.assertFalse(self.requests)

    def test_visual_move_to_rejects_invalid_specifications_and_captures(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        start = stage('start', 'FixedState', state='current')
        goal = dict(backend='yolo_obb', target='grasp', solver='cartesian')
        invalid_graphs = [
            [stage('goal', 'MoveTo', **(goal | {'pose': 'home'}))],
            [stage('goal', 'MoveTo', **(goal | {'target': 'home'}))],
            [stage('goal', 'MoveTo', **(goal | {'solver': 'joint'}))],
            [stage('goal', 'MoveTo', **(goal | {'backend': 'unknown'}))],
            [stage('goal', 'MoveTo', pose='test_pose', solver='cartesian')],
            [stage('pregrasp', 'MoveTo', **(goal | {'target': 'pregrasp'})),
             stage('grasp', 'MoveTo', **(goal | {'backend': 'yolo_foundationpose'}))],
        ]
        self.requests.clear()
        for i, invalid in enumerate(invalid_graphs):
            self.assertFalse(self.tree_goal(leaf(make_spec([start, *invalid])), f'invalid-{i}').accepted)
        self.assertFalse(self.requests)
        for override, message in [
            ({'backend': 'yolo_foundationpose'}, 'backend mismatch'),
            ({'captured_at': 1.}, 'capture expired'),
            ({'arm': 'right'}, 'arm or frame mismatch'),
        ]:
            self.candidate_override = override
            self.requests.clear()
            failed = self.run_task([start, stage('goal', 'MoveTo', **goal)], 'bad-capture', status=6)
            self.assertIn(message, failed)
            self.assertEqual(self.requests, [('left', 'yolo_obb')])
        self.assertFalse(self.native_solutions)

    def test_rejects_bad_interfaces_and_blocks_stale_measurements(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        self.assertFalse(self.tree_goal(leaf(make_spec([
            stage('start', 'FixedState', state='current'),
            stage('connect', 'Connect', solver='joint'),
        ])), 'one-sided').accepted)
        self.assertFalse(self.tree_goal(leaf(make_spec([
            stage('start', 'FixedState', state='current'),
            stage('goal', 'FixedState', state='test_pose'),
        ])), 'two-generators').accepted)
        self.assertFalse(self.tree_goal(leaf(make_spec([
            stage('start', 'FixedState', state='current'),
            stage('relative', 'MoveRelative', frame='world', axis='z', distance_m=0.),
        ])), 'zero-distance').accepted)
        self.assertFalse(self.tree_goal(leaf(make_spec([
            stage('start', 'FixedState', state='current'),
            stage('relative', 'MoveRelative', frame='world', axis='z', distance_m=1e300),
        ])), 'huge-distance').accepted)
        failed = self.run_task([
            stage('start', 'FixedState', state='current'),
            stage('target', 'MoveTo', pose='missing_pose', solver='joint'),
        ], 'unknown-pose', status=6)
        self.assertIn('missing_pose', failed)
        self.omit_measured_finger = True
        wait_until(lambda: not self.metadata()['native_plan_ready'])
        self.assertIn(self.joints[-1], self.metadata()['native_plan_ready_message'])
        self.publish_measured = False
        wait_until(lambda: 'Fresh measured joint feedback' in self.metadata()['native_plan_ready_message'])
        self.assertFalse(self.tree_goal(leaf(make_spec([
            stage('start', 'FixedState', state='current'),
        ])), 'stale').accepted)


class SimulatedMtcTask(PlanningAdapterFixture):
    urdf, srdf = NativeMtcTask.urdf, NativeMtcTask.srdf
    joints, positions = NativeMtcTask.joints, NativeMtcTask.positions
    extra_parameters = NativeMtcTask.extra_parameters | {'mode': 'simulation'}

    def setUp(self):
        self.simulated_joints = None
        super().setUp()
        self.simulated_joints = self.node.create_publisher(JointState, '/joint_states', 10)

    def publish(self):
        publisher = self.simulated_joints
        if publisher is not None:
            sample = JointState(name=self.joints, position=self.positions)
            sample.header.stamp = self.node.get_clock().now().to_msg()
            publisher.publish(sample)

    def test_orders_stages_by_edges_and_publishes_preview(self):
        wait_until(lambda: self.metadata().get('native_plan_ready'))
        previews = []
        sub = self.node.create_subscription(DisplayTrajectory, '/display_planned_path', previews.append, 10)
        try:
            spec = make_spec([
                stage('end', 'FixedState', state='test_pose'),
                stage('motion', 'MoveRelative', frame='world', axis='x', distance_m=.02),
            ], [{'from': 'motion', 'to': 'end'}])
            run_spec = make_spec([stage('start', 'FixedState', state='current'),
                                  stage('move', 'MoveTo', pose='test_pose', solver='joint')])
            self.assertFalse(self.tree_goal(leaf(run_spec, operation='run'), 'simulated-run').accepted)
            handle = self.tree_goal(leaf(spec), 'simulate')
            self.assertTrue(handle.accepted, self.metadata())
            result = self.wait(handle.get_result_async(), timeout=35)
            self.assertEqual(result.status, 4, result.result.return_message)
            wait_until(lambda: previews)
            motion, = previews[-1].trajectory
            points = motion.joint_trajectory.points
            self.assertAlmostEqual(points[0].positions[0], .12, places=3)
            self.assertAlmostEqual(points[-1].positions[0], .14, places=3)
            self.assertFalse(self.native_solutions)
        finally:
            self.node.destroy_subscription(sub)


if __name__ == '__main__':
    unittest.main()
