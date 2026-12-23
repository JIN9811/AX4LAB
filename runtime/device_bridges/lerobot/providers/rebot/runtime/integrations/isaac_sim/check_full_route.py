"""Known-pose PhysX validation of the saved printer -> scale -> UTM MTC stages.

ROS75 only. Plans every segment before motion. Uses the existing native MTC
planner and placement geometry; never calls a physical camera, scale or motor.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial.transform import Rotation
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.serialization import serialize_message, deserialize_message
from sensor_msgs.msg import JointState
from geometry_msgs.msg import PoseStamped, Pose
from moveit_msgs.msg import (PlanningScene, PlanningSceneComponents, CollisionObject,
                             AttachedCollisionObject, AllowedCollisionEntry, RobotTrajectory)
from moveit_msgs.srv import GetPlanningScene, ApplyPlanningScene
from control_msgs.action import FollowJointTrajectory
from control_msgs.msg import JointTolerance
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from shape_msgs.msg import SolidPrimitive

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'src/rebot_vr_mock'))
from scale_transfer_geometry import (scale_transfer_candidates, POSE_TARGETS,
                                     RIGHT_SCALE_CARRY_SEED, RIGHT_UTM_CARRY_SEED)
from mtc_weigh_transfer import execute_weigh_steps
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.grasp_geometry import fk
from scene_setup import LAB

STATE = Path('/sim')
OBJECT = 'grasp_search_specimen'
FINGERS = ['right_gripper_left', 'right_gripper_right',
           'right_gripper_left_asset', 'right_gripper_right_asset']


def matrix(pose):
    m = np.eye(4)
    m[:3, 3] = [pose.position.x, pose.position.y, pose.position.z]
    m[:3, :3] = Rotation.from_quat([pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w]).as_matrix()
    return m


def pose(m):
    p = Pose()
    p.position.x, p.position.y, p.position.z = map(float, m[:3, 3])
    p.orientation.x, p.orientation.y, p.orientation.z, p.orientation.w = map(float, Rotation.from_matrix(m[:3, :3]).as_quat())
    return p


def target(m):
    return {'position': m[:3, 3].tolist(), 'orientation': Rotation.from_matrix(m[:3, :3]).as_quat().tolist()}


def allow(acm, names, enabled):
    for name in [OBJECT, *names]:
        if name not in acm.entry_names:
            acm.entry_names.append(name)
            for row in acm.entry_values:
                row.enabled.append(False)
            acm.entry_values.append(AllowedCollisionEntry(enabled=[False] * len(acm.entry_names)))
    a = acm.entry_names.index(OBJECT)
    for name in names:
        b = acm.entry_names.index(name)
        acm.entry_values[a].enabled[b] = acm.entry_values[b].enabled[a] = enabled


def object_message(world):
    obj = CollisionObject(id=OBJECT, operation=CollisionObject.ADD)
    obj.header.frame_id = 'world'
    obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.05] * 3)]
    obj.primitive_poses = [pose(world)]
    return obj


def attach_message(relative):
    body = AttachedCollisionObject(link_name='right_tcp', touch_links=FINGERS)
    body.object = object_message(relative)
    body.object.header.frame_id = 'right_tcp'
    return body


class Check(Node):
    def __init__(self, folder):
        super().__init__('isaac_full_route_check')
        self.folder = folder
        self.joints = None
        self.object = None
        self.motion_max_z = None
        self.create_subscription(JointState, '/joint_states', lambda m: setattr(self, 'joints', m), 10)
        self.create_subscription(PoseStamped, '/isaac/specimen_pose', self.object_state, 10)
        self.query = self.create_client(GetPlanningScene, '/get_planning_scene')
        self.apply = self.create_client(ApplyPlanningScene, '/apply_planning_scene')
        self.arm = ActionClient(self, FollowJointTrajectory, '/right_arm_controller/follow_joint_trajectory')
        self.finger = ActionClient(self, FollowJointTrajectory, '/right_gripper_controller/follow_joint_trajectory')
        self.report = {'environment': 'isaac_sim', 'perception': 'known spawned STL pose',
                       'physical_attachment': False, 'stages': [], 'success': False}
        self.wait(condition=lambda: self.joints is not None and self.object is not None, timeout=30)
        self.model = ET.parse(LAB / 'exports/isaac/robot.urdf').getroot()

    def object_state(self, message):
        self.object = message.pose
        if self.motion_max_z is not None:
            self.motion_max_z = max(self.motion_max_z, message.pose.position.z)

    def wait(self, future=None, condition=None, timeout=300):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=.01)
            if future is not None and future.done():
                return future.result()
            if condition is not None and condition():
                return
        raise TimeoutError('Full-route check timed out')

    def mark(self, name, **data):
        event = {'stage': name, 'object': matrix(self.object).tolist(), **data}
        self.report['stages'].append(event)
        (self.folder / 'report.json').write_text(json.dumps(self.report, indent=2))
        print(name, json.dumps(data), flush=True)

    def scene(self):
        assert self.query.wait_for_service(timeout_sec=20)
        return self.wait(self.query.call_async(GetPlanningScene.Request(
            components=PlanningSceneComponents(components=1023)))).scene

    def update(self, scene):
        assert self.wait(self.apply.call_async(ApplyPlanningScene.Request(scene=scene))).success

    def tcp(self, joints=None):
        return fk(self.model, joints or dict(zip(self.joints.name, self.joints.position)))['right_tcp']

    def execute(self, path, finger=False):
        client = self.finger if finger else self.arm
        assert client.wait_for_server(timeout_sec=10)
        goal = FollowJointTrajectory.Goal(trajectory=path)
        self.motion_max_z = self.object.position.z
        if finger and path.points[-1].positions[0] < .03:
            goal.goal_tolerance = [JointTolerance(name=n, position=.002) for n in path.joint_names]
        handle = self.wait(client.send_goal_async(goal))
        assert handle.accepted, 'Goal rejected'
        outcome = self.wait(handle.get_result_async())
        assert outcome.status == 4, (outcome.status, outcome.result.error_string)

    def grip(self, opened):
        path = RobotTrajectory().joint_trajectory
        path.joint_names = ['right_gripper_joint1', 'right_gripper_joint2']
        actual = dict(zip(self.joints.name, self.joints.position))
        path.points = [JointTrajectoryPoint(positions=[max(0., actual[n]) for n in path.joint_names]),
                       JointTrajectoryPoint(positions=[.035 if opened else .0235] * 2, time_from_start=Duration(sec=1))]
        self.execute(path, finger=True)
        if not opened:
            actual = dict(zip(self.joints.name, self.joints.position))
            assert min(actual[n] for n in path.joint_names) > .0236, 'No jaw blockage/contact'
        return True

    def native(self, label, scene, request):
        folder = self.folder / label
        folder.mkdir(exist_ok=True)
        (folder / 'scene.cdr').write_bytes(serialize_message(scene))
        (folder / 'request.json').write_text(json.dumps({'side': 'right', **request}, allow_nan=False))
        params = self.folder / 'params.yaml'
        if not params.exists():
            subprocess.run([sys.executable, str(ROOT / 'console/runtime/planning_parameters.py'),
                            '--node-name', 'graspnet_pick_planner', '--output', str(params)], check=True)
        for attempt in range(3):
            with (folder / 'planner.log').open('w') as log:
                process = subprocess.Popen(['/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/graspnet_pick_plan',
                                            str(folder), '--ros-args', '--params-file', str(params)], stdout=log, stderr=subprocess.STDOUT)
                try:
                    self.wait(condition=lambda: process.poll() is not None, timeout=900)
                except BaseException:
                    process.terminate()
                    process.wait(timeout=10)
                    raise
            output = (folder / 'planner.log').read_text()
            if not process.returncode or 'MTC planning failed:' not in output:
                break
            # OMPL samples can fail the native retimed-path collision check.
            # Retry planning only, with identical geometry and all guards intact.
            (folder / f'planner-attempt-{attempt + 1}.log').write_text(output)
            self.mark(label + '_plan_rejected', attempt=attempt + 1)
        if process.returncode:
            raise RuntimeError(f'{label} native MTC failed: {(folder / "planner.log").read_text()[-3000:]}')
        result = json.loads((folder / 'result.json').read_text())
        paths = {name: deserialize_message((folder / f'segment-{i}.cdr').read_bytes(), RobotTrajectory)
                 for i, name in enumerate(result['arm_stages'])}
        result['continuous_paths'] = {entry['targets'][0]: {
            'targets': entry['targets'],
            'trajectory': deserialize_message((folder / f'continuous-{i}.cdr').read_bytes(), RobotTrajectory)}
            for i, entry in enumerate(result.get('continuous_segments', []))}
        self.mark(label + '_planned', stages=result['arm_stages'])
        return result, paths


def main():
    if os.environ.get('ROS_DOMAIN_ID') != '75' or not STATE.is_dir():
        raise RuntimeError('Only the isolated Isaac ROS75 container may run this check')
    parser = argparse.ArgumentParser()
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--grasp-pitch', type=float, default=10.)
    args = parser.parse_args()
    folder = STATE / 'full-route'
    folder.mkdir(exist_ok=True)
    rclpy.init()
    check = Check(folder)
    try:
        saved = json.loads((ROOT / '.runtime/task-console/tasks/printer-scale-utm-right.json').read_text())
        children = saved['task']['root']['children']
        pick_spec, transfer_spec = children[1]['params']['mtc'], children[2]['params']['mtc']
        check.report.update(task_id=saved['task']['id'], revision=saved['revision'])
        source = json.loads((STATE / 'printer-specimen.json').read_text())
        supports = json.loads((STATE / 'supports.json').read_text())
        scale = Region(surface='scale_pan', circle=True, **supports['scale_pan'])
        utm = Region(surface='utm_platen', circle=True, **supports['utm_platen'])
        reference = matrix(check.object)
        assert abs(reference[2, 3] - source['bed_top_m'] - .025) < .002, 'Start with specimen on printer bed'
        # Fit the planning box exactly to the known supporting plane; PhysX's
        # contact solver can leave micrometre-scale penetration at rest.
        reference[2, 3] = source['bed_top_m'] + .025 * float(np.abs(reference[2, :3]).sum()) + .0001
        scene = check.scene()
        scene.world.collision_objects = [x for x in scene.world.collision_objects if x.id not in (OBJECT, 'isaac_specimen')]
        scene.world.collision_objects.append(object_message(reference))
        scene.robot_state.attached_collision_objects = []
        joints = dict(zip(scene.robot_state.joint_state.name, scene.robot_state.joint_state.position))
        for n in ('right_gripper_joint1', 'right_gripper_joint2'):
            scene.robot_state.joint_state.position[scene.robot_state.joint_state.name.index(n)] = .035
        allow(scene.allowed_collision_matrix, FINGERS, True)
        grasp = np.eye(4)
        grasp[:3, :3] = Rotation.from_euler('y', args.grasp_pitch, degrees=True).as_matrix()
        grasp[:3, 3] = reference[:3, 3] + grasp[:3, :3] @ [.0068, 0., 0.]
        pre = grasp.copy()
        pre[0, 3] -= .0868
        pick_request = dict(phase='printer_pick_home', preview=True, mtc=pick_spec,
            source_support={'id': 'ax4lab_printer_right_bed_z', 'z': source['bed_top_m']},
            printer_exit_direction=[-1., 0., 0.], printer_exit_plane_m=-.57,
            observation_joints={n: joints[n] for n in joints if n.startswith('right_joint')},
            candidates=[dict(index=0, pregrasp=target(pre), grasp=target(grasp), closed_finger=.025)],
            joint_velocity_scale=.3, joint_acceleration_scale=.3, cartesian_velocity_scale=.3, cartesian_acceleration_scale=.3)
        pick_result, pick_paths = check.native('printer_pick', scene, pick_request)
        planned_grasp = dict(joints, **dict(zip(pick_paths['grasp'].joint_trajectory.joint_names,
                                                pick_paths['grasp'].joint_trajectory.points[-1].positions)))
        relative = np.linalg.inv(check.tcp(planned_grasp)) @ reference
        future = copy.copy(scene)
        future.world = copy.copy(scene.world)
        future.robot_state = copy.deepcopy(scene.robot_state)
        future.world.collision_objects = [o for o in future.world.collision_objects if o.id != OBJECT]
        future.robot_state.attached_collision_objects = [attach_message(relative)]
        end = pick_paths['observation'].joint_trajectory
        end_joints = dict(joints, **dict(zip(end.joint_names, end.points[-1].positions)),
                          right_gripper_joint1=.025, right_gripper_joint2=.025)
        future.robot_state.joint_state.position = [end_joints[n] for n in future.robot_state.joint_state.name]
        choices, placements = scale_transfer_candidates(relative, reference, [.05] * 3, scale, utm, 'right', .025,
                                                         aligned_placements=True)
        for c in choices:
            c.update(scale_carry_seed=RIGHT_SCALE_CARRY_SEED, carry_seed=RIGHT_UTM_CARRY_SEED)
            for name in (*POSE_TARGETS, 'scale_settled_pose', 'scale_regrasp_pose', 'object_settled_pose'):
                c[name] = target(c[name])
        result, transfer_paths = check.native('scale_utm', future, dict(phase='weigh_transfer', mtc=transfer_spec,
            open_finger=.035, source_support={'id': 'cas_scale_pan', 'z': scale.z},
            destination_support={'id': 'qm100t_fixed', 'z': utm.z}, candidates=choices,
            joint_velocity_scale=.3, joint_acceleration_scale=.3, cartesian_velocity_scale=.3, cartesian_acceleration_scale=.3))
        placement = placements[result['index']]
        check.report['all_paths_planned'] = True
        check.mark('all_paths_planned')
        if not args.execute:
            return
        acm = copy.deepcopy(scene.allowed_collision_matrix)
        def scene_action(action):
            diff = PlanningScene(is_diff=True)
            diff.robot_state.is_diff = True
            if action in ('attach', 'scale_attach'):
                actual_relative = np.linalg.inv(check.tcp()) @ matrix(check.object)
                position_error = np.linalg.norm(actual_relative[:3, 3] - relative[:3, 3])
                angle_error = Rotation.from_matrix(relative[:3, :3].T @ actual_relative[:3, :3]).magnitude()
                assert position_error < .008 and angle_error < .15, ('Grip slipped from planned transform', position_error, angle_error)
                diff.robot_state.attached_collision_objects = [attach_message(actual_relative)]
            elif action in ('detach', 'scale_detach'):
                body = attach_message(relative)
                body.object.operation = CollisionObject.REMOVE
                diff.robot_state.attached_collision_objects = [body]
                diff.world.collision_objects = [object_message(matrix(check.object))]
            elif action == 'scale_allow_contact':
                allow(acm, [*FINGERS, 'cas_scale_pan'], True)
            elif action == 'restore_scale_collision':
                allow(acm, ['cas_scale_pan'], False)
            elif action == 'restore_source_collision':
                allow(acm, ['ax4lab_printer_right_bed_z'], False)
            else:
                raise ValueError(action)
            diff.allowed_collision_matrix = acm
            check.update(diff)
            check.mark(action)
        initial = PlanningScene(is_diff=True)
        initial.robot_state.is_diff = True
        initial.allowed_collision_matrix = acm
        initial.world.collision_objects = [object_message(reference)]
        check.update(initial)
        check.grip(True)
        consumed = set()
        for step in pick_spec['branches'][0]['stages']:
            if step.get('target') in consumed:
                continue
            if 'action' in step:
                scene_action(step['action'])
            elif step['target'] == 'close':
                check.grip(False)
                check.mark('printer_contact')
            else:
                name = step['target']
                continuous = pick_result['continuous_paths'].get(name)
                path = continuous['trajectory'] if continuous else pick_paths[name]
                check.execute(path.joint_trajectory)
                if continuous:
                    consumed.update(continuous['targets'][1:])
                check.mark(name, continuous_targets=continuous['targets'] if continuous else [],
                           measured_max_z=check.motion_max_z)
                if name == 'lift':
                    assert check.motion_max_z - reference[2, 3] > .035, 'No actual pickup'
                    held = np.linalg.inv(check.tcp()) @ matrix(check.object)
                    assert np.linalg.norm(held[:3, 3] - relative[:3, 3]) < .008, 'Specimen lost during printer exit'
        def move(name):
            continuous = result['continuous_paths'].get(name)
            path = continuous['trajectory'] if continuous else transfer_paths[name]
            check.execute(path.joint_trajectory)
            check.mark(name, continuous_targets=continuous['targets'] if continuous else [])
            if name == 'scale_lift':
                assert check.object.position.z - (scale.z + .025) > .02, 'No actual scale regrasp'
        def read_weight(timeout):
            # No serial scale access from a simulated run. Verify support only;
            # report the absent sensor explicitly instead of inventing grams.
            check.wait(condition=lambda: abs(check.object.position.z - scale.z - .025) < .004, timeout=20)
            expected = placement['scale']['object_settled'][:3, 3]
            assert np.linalg.norm(matrix(check.object)[:2, 3] - expected[:2]) < .01, 'Missed scale pan'
            check.mark('scale_supported', measurement_state='not_available_in_simulation', weight_g=None)
            return None
        execute_weigh_steps(transfer_spec['branches'][0]['stages'], move=move, gripper=check.grip,
                            scene_action=scene_action, read_weight=read_weight,
                            continuous=result['continuous_paths'])
        check.wait(condition=lambda: abs(check.object.position.z - utm.z - .025) < .004, timeout=20)
        expected = placement['utm']['object_settled'][:3, 3]
        assert np.linalg.norm(matrix(check.object)[:2, 3] - expected[:2]) < .01, 'Missed UTM platen'
        orientation_error = Rotation.from_matrix(placement['utm']['object_settled'][:3, :3].T @
                                                 matrix(check.object)[:3, :3]).magnitude()
        assert orientation_error < np.deg2rad(5), 'Specimen is not aligned with the planned UTM face'
        check.report['success'] = True
        check.mark('utm_supported_and_arm_home', weight_g=None,
                   orientation_error_deg=float(np.rad2deg(orientation_error)))
        print('FULL_ROUTE_PASSED', flush=True)
    except BaseException as exc:
        check.report['error'] = str(exc)
        check.mark('failed')
        raise
    finally:
        check.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
