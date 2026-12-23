#!/usr/bin/env python3
"""Native MTC grasp strategies with synthetic IK, obstacles and an isolated mock action server."""
import json
import os
import re
import subprocess
import threading
import time
import unittest

from geometry_msgs.msg import Pose
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive
from std_srvs.srv import Trigger

from planning_adapter_smoke import PlanningAdapterFixture


def fixture_robot():
    urdf = ['<link name="world"/>']
    srdf = []
    names = []
    extra = {'ompl.response_adapters': ['default_planning_response_adapters/AddTimeOptimalParameterization'],
             'ompl.planner_configs.RRTConnect.type': 'geometric::RRTConnect'}
    for arm, y in [('left', .3), ('right', -.3)]:
        parent = 'world'
        for i, axis in enumerate(['1 0 0', '0 1 0', '0 0 1', '1 0 0', '0 1 0', '0 0 1']):
            name = f'{arm}_joint{i + 1}'
            child = f'{arm}_tcp' if i == 5 else f'{name}_link'
            kind = 'prismatic' if i < 3 else 'revolute'
            geometry = '<collision><geometry><sphere radius="0.008"/></geometry></collision>' if i == 5 else ''
            urdf.extend([f'<link name="{child}">{geometry}</link>',
                         f'<joint name="{name}" type="{kind}"><parent link="{parent}"/><child link="{child}"/>'
                         f'<origin xyz="0 {y if i == 0 else 0} 0"/><axis xyz="{axis}"/>'
                         f'<limit lower="-1" upper="1" velocity="1" effort="10"/></joint>'])
            names.append(name)
            parent = child
        srdf.append(f'<group name="{arm}_arm"><chain base_link="world" tip_link="{arm}_tcp"/></group>')
        extra[f'robot_description_kinematics.{arm}_arm.kinematics_solver'] = 'kdl_kinematics_plugin/KDLKinematicsPlugin'
        extra[f'ompl.{arm}_arm.planner_configs'] = ['RRTConnect']
    srdf.append('<group name="both_arms"><group name="left_arm"/><group name="right_arm"/></group>')
    robot = lambda parts: '<robot name="bt_teaching_fixture">' + ''.join(parts) + '</robot>'
    return robot(urdf), robot(srdf), names, extra


def candidate(index, pre_x, grasp_x, y=.3):
    pose = lambda x: {'position': [x, y, 0.], 'orientation': [0., 0., 0., 1.]}
    return {'index': index, 'pregrasp': pose(pre_x), 'grasp': pose(grasp_x)}


class GraspPlanning(PlanningAdapterFixture):
    urdf, srdf, joints, extra_parameters = fixture_robot()
    positions = [0.] * len(joints)

    def setUp(self):
        self.obstacle = None
        super().setUp()
        self.choices = [candidate(7, .12, .15), candidate(8, .03, .05)]
        self.capture = time.time()
        self.backend = 'graspnet'
        self.requests = []
        self.model_ok = True
        self.replaced = False
        self.detect_delay = 0.
        self.detect_started = threading.Event()
        self.services = []
        for endpoint in ['models/load', 'models/unload', 'left/mtc_candidate', 'left/mtc_detect', 'right/mtc_candidate']:
            def callback(_, response, name=endpoint):
                self.requests.append(name)
                if name.startswith('models/'):
                    response.success, response.message = self.model_ok, name
                else:
                    if name.endswith('detect'):
                        self.detect_started.set()
                        time.sleep(self.detect_delay)
                    arm = name.split('/')[0]
                    payload = {'arm': arm, 'frame': 'world', 'backend': self.backend, 'captured_at': self.capture,
                               'run_id': 'new-capture' if self.replaced and name.endswith('candidate') else 'capture',
                               'candidates': self.choices, **self.choices[0]}
                    response.success, response.message = True, json.dumps(payload)
                return response
            self.services.append(self.node.create_service(Trigger, '/grasp_search/' + endpoint, callback))

    def scene_response(self, request, response):
        response = super().scene_response(request, response)
        if self.obstacle:
            obj = CollisionObject(id='fixture-obstacle', operation=CollisionObject.ADD)
            obj.header.frame_id = 'world'
            pose = Pose()
            pose.position.x, pose.position.y, pose.position.z = self.obstacle
            pose.orientation.w = 1.
            obj.primitives = [SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[.012])]
            obj.primitive_poses = [pose]
            response.scene.world.collision_objects = [obj]
        return response

    @staticmethod
    def grasp(mode='', strategy='', arm='left'):
        return f'<GraspCandidate name="g" group="{arm}_arm" velocity="0.2" acceleration="0.2" {mode} {strategy}/>'

    def run_leaf(self, body, success=True):
        handle = self.tree_goal(body)
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), timeout=35)
        if success:
            self.assertEqual(result.status, 4, result.result.return_message)
        else:
            self.assertNotEqual(result.status, 4, result.result.return_message)
        return result.result.return_message

    def test_strategies_and_cartesian_collision(self):
        self.run_leaf(self.grasp())
        self.assertFalse(self.native_solutions)
        self.run_leaf(self.grasp(strategy='strategy="alternatives"'))
        self.assertTrue(any('#8 (alternatives, solutions=2' in event for event in self.events), self.events)
        self.obstacle = (.145, .3, 0.)
        self.run_leaf(self.grasp(mode='mode="execute"'), success=False)
        self.assertFalse(self.native_solutions)
        self.run_leaf(self.grasp(mode='mode="execute"', strategy='strategy="fallbacks"'))
        self.assertEqual(len(self.native_solutions), 1)
        path = self.native_solutions[0].sub_trajectory[-1].trajectory.joint_trajectory
        self.assertEqual(set(path.joint_names), set(self.joints[:6]))
        self.assertAlmostEqual(path.points[-1].positions[path.joint_names.index('left_joint1')], .05, places=3)

    def test_detection_binding_and_model_failure(self):
        detect = '<GraspDetect name="detect" group="left_arm"/>'
        load = '<GraspModel name="load" operation="load"/>'
        unload = '<GraspModel name="unload" operation="unload"/>'
        self.run_leaf('<Sequence name="s">' + load + detect + self.grasp() + unload + '</Sequence>')
        self.assertEqual(self.requests, ['models/load', 'left/mtc_detect', 'left/mtc_candidate', 'models/unload'])
        self.model_ok = False
        self.assertIn('load failed', self.run_leaf(load, success=False))
        self.replaced = True
        self.assertIn("tree's detection", self.run_leaf('<Sequence name="s">' + detect + self.grasp() + '</Sequence>', success=False))
        self.choices = [candidate(1, .02, .04, y=-.3)]
        for backend in ['yolo_obb', 'yolo_foundationpose']:
            self.backend = backend
            self.run_leaf(self.grasp(arm='right'))
        self.capture -= 121.
        self.assertIn('expired', self.run_leaf(self.grasp(mode='mode="execute"', arm='right'), success=False))
        self.assertFalse(self.native_solutions)

    def test_merge_disjoint_plans_and_combined_collision(self):
        def save(name, joints, positions):
            state = self.root / f'{name}.json'
            state.write_text(json.dumps({'state_name': name, 'names': joints, 'positions': positions}))
            binary = os.environ['WAREHOUSE_FIXTURE_BINARY']
            subprocess.run([binary, str(self.database), str(state)], check=True, capture_output=True)
        save('left-near', self.joints[:6], [.1, 0., 0., 0., 0., 0.])
        save('right-near', self.joints[6:], [.07, 0., 0., 0., 0., 0.])
        def merge(left, right):
            return (f'<MtcMerge name="both" left_state="{left}" right_state="{right}"'
                    ' velocity="0.2" acceleration="0.2"/>')
        body = merge('left-near', 'right-near')
        self.run_leaf(body)
        self.run_leaf(body.replace('0.2', '0.05'))
        durations = [float(match[1]) for event in self.events
                     if (match := re.search(r'arm poses \(([\d.]+) s\)', event))]
        self.assertEqual(len(durations), 2, self.events)
        self.assertGreater(durations[1], durations[0] * 1.5)
        self.assertFalse(self.native_solutions)
        save('left-center', self.joints[:6], [0., -.3, 0., 0., 0., 0.])
        save('right-center', self.joints[6:], [0., .3, 0., 0., 0., 0.])
        self.run_leaf(merge('left-center', 'right-center'), success=False)
        self.assertFalse(self.native_solutions)

    def test_cancel_detection_stops_sequence(self):
        self.detect_delay = 2.
        body = '<Sequence name="s"><GraspDetect name="detect" group="left_arm"/>' + self.grasp(mode='mode="execute"') + '</Sequence>'
        handle = self.tree_goal(body)
        self.assertTrue(self.detect_started.wait(3))
        self.wait(handle.cancel_goal_async())
        result = self.wait(handle.get_result_async(), timeout=1)
        self.assertEqual(result.status, 5)
        self.assertEqual(self.requests, ['left/mtc_detect'])
        self.assertFalse(self.native_solutions)


if __name__ == '__main__':
    unittest.main()
