#!/usr/bin/env python3
"""Synthetic MTC/ROS integration in isolated domain 178; no physical hardware.

A one-joint test robot, synthetic scene/owner topics and a fake native action
exercise real MTC gripper planning and completion-aware native cancellation.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest

import rclpy
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from std_msgs.msg import String
from std_srvs.srv import Trigger
from sensor_msgs.msg import JointState
from moveit_msgs.srv import GetPlanningScene
from rcl_interfaces.srv import SetParameters
from rcl_interfaces.msg import SetParametersResult
from moveit_task_constructor_msgs.action import ExecuteTaskSolution
from btcpp_ros2_interfaces.action import ExecuteTree
import yaml

URDF = '''<robot name="bt_fixture"><link name="base"/><link name="finger"/>
<joint name="left_gripper_joint1" type="prismatic"><parent link="base"/><child link="finger"/>
<axis xyz="1 0 0"/><limit lower="0" upper="0.04" velocity="0.1" effort="10"/></joint></robot>'''
SRDF = '''<robot name="bt_fixture"><group name="left_gripper"><joint name="left_gripper_joint1"/></group>
<group_state name="open" group="left_gripper"><joint name="left_gripper_joint1" value="0.03"/></group_state>
<group_state name="closed" group="left_gripper"><joint name="left_gripper_joint1" value="0"/></group_state></robot>'''


class PlanningAdapterFixture(unittest.TestCase):
    urdf, srdf = URDF, SRDF
    joints, positions = ["left_gripper_joint1"], [0.0]
    @classmethod
    def setUpClass(cls):
        if os.environ.get('ROS_DOMAIN_ID') != '178':
            raise RuntimeError('Synthetic planning tests require isolated domain 178')
        rclpy.init()

    @classmethod
    def tearDownClass(cls):
        rclpy.shutdown()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='bt-fixture-')
        self.root = Path(self.temporary.name)
        self.database = self.root / 'warehouse.sqlite3'
        db = sqlite3.connect(self.database)
        db.executescript('CREATE TABLE WarehouseIndex (MangledTableName TEXT PRIMARY KEY, MessageMD5 BLOB NOT NULL, WarehouseCollectionName TEXT NOT NULL, WarehouseDatabaseName TEXT NOT NULL, MessageDataType TEXT NOT NULL); CREATE TABLE "T_moveit_robot_states@robot_states" (Data BLOB NOT NULL, M_id INTEGER PRIMARY KEY AUTOINCREMENT, M_creation_time INTEGER, M_robot_id BLOB, M_state_id BLOB);')
        db.execute('PRAGMA user_version=10')
        db.execute('INSERT INTO WarehouseIndex VALUES (?,?,?,?,?)', ('T_moveit_robot_states@robot_states', bytes.fromhex('fe4c0055306d1f60803220bb92cb9097'), 'robot_states', 'moveit_robot_states', 'moveit_msgs::msg::RobotState'))
        db.execute('create table fixture_marker(value TEXT)')
        db.execute("insert into fixture_marker values ('unchanged')")
        db.commit()
        db.close()
        self.original_hash = hashlib.sha256(self.database.read_bytes()).hexdigest()
        params = {'mode': 'planning', 'groot2_port': 1688, 'tick_frequency': 50,
                  'robot_description': self.urdf, 'robot_description_semantic': self.srdf,
                  'teaching_trajectory_directory': str(self.root / 'trajectories'),
                  'planning_pipelines': ['ompl'], 'ompl.planning_plugins': ['ompl_interface/OMPLPlanner'],
                  'warehouse_host': str(self.database), 'warehouse_port': 0, 'warehouse_plugin': 'warehouse_ros_sqlite::DatabaseConnection',
                  'robot_description_planning.joint_limits.left_gripper_joint1.has_acceleration_limits': True,
                  'robot_description_planning.joint_limits.left_gripper_joint1.max_acceleration': 1.0}
        for joint in self.joints:
            params[f'robot_description_planning.joint_limits.{joint}.has_acceleration_limits'] = True
            params[f'robot_description_planning.joint_limits.{joint}.max_acceleration'] = 1.0
        params.update(getattr(self, 'extra_parameters', {}))
        config = self.root / 'params.yaml'
        config.write_text(yaml.safe_dump({'bt_console': {'ros__parameters': params}}))
        self.node = rclpy.create_node('synthetic_planning_' + self._testMethodName)
        self.move_group = rclpy.create_node('move_group')
        for name, value in params.items():
            if name.startswith(('robot_description', 'ompl.')) or name == 'planning_pipelines':
                self.move_group.declare_parameter(name, value)
        group = ReentrantCallbackGroup()
        self.behavior = 'success'
        self.native_solutions = []
        self.preparations = []
        self.native_started = threading.Event()
        self.native_canceled = threading.Event()
        self.release = threading.Event()
        self.native = ActionServer(self.node, ExecuteTaskSolution, '/mtc_native/execute_task_solution',
                                   self.native_execute, goal_callback=self.native_goal,
                                   cancel_callback=lambda _: CancelResponse.ACCEPT, callback_group=group)
        self.scene = self.node.create_service(GetPlanningScene, '/get_planning_scene', self.scene_response, callback_group=group)
        self.events = []
        self.event_sub = self.node.create_subscription(String, '/bt_console/events', lambda msg: self.events.append(msg.data), 100, callback_group=group)
        self.coordinator = self.node.create_service(SetParameters, '/planning/prepare_teaching_replay', self.prepare_replay, callback_group=group)
        self.health = self.node.create_publisher(String, '/hardware/output_status', 10)
        self.targets = self.node.create_publisher(JointState, '/hardware/accepted_targets', 10)
        self.measured = self.node.create_publisher(JointState, '/hardware/joint_states', 10)
        self.timer = self.node.create_timer(.05, self.publish, callback_group=group)
        self.client = ActionClient(self.node, ExecuteTree, '/bt_console/execute_tree', callback_group=group)
        self.info = self.node.create_client(Trigger, '/bt_console/info', callback_group=group)
        self.states = self.node.create_client(Trigger, '/bt_console/list_states', callback_group=group)
        self.trajectories = self.node.create_client(Trigger, '/bt_console/list_trajectories', callback_group=group)
        self.executor = MultiThreadedExecutor(num_threads=5)
        self.executor.add_node(self.node)
        self.executor.add_node(self.move_group)
        self.thread = threading.Thread(target=self.executor.spin)
        self.thread.start()
        self.log = (self.root / 'runtime.log').open('w+')
        binary = os.environ.get('BT_CONSOLE_BINARY', '/build/install/rebot_bt_console/lib/rebot_bt_console/bt_console')
        self.process = subprocess.Popen([binary, '--ros-args', '--params-file', str(config)], stdout=self.log, stderr=subprocess.STDOUT)
        self.addCleanup(self.cleanup)
        self.assertTrue(self.client.wait_for_server(timeout_sec=5))
        self.assertTrue(self.info.wait_for_service(timeout_sec=5))
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if self.metadata()['ready']:
                break
            time.sleep(.05)
        else:
            self.fail('Synthetic planning runtime not ready')

    def cleanup(self):
        self.release.set()
        self.process.send_signal(signal.SIGINT)
        try:
            self.process.wait(timeout=22)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.executor.shutdown(timeout_sec=5)
        self.thread.join(timeout=5)
        self.native.destroy()
        self.move_group.destroy_node()
        self.node.destroy_node()
        print("Events:", self.events)
        print("Runtime exit:", self.process.returncode)
        self.log.seek(0)
        print(self.log.read())
        self.log.close()
        self.temporary.cleanup()

    def publish(self):
        self.health.publish(String(data=json.dumps({'enabled': getattr(self, 'owner_enabled', True),
                                                    'fault': '', 'hold_requested': False})))
        sample=JointState(name=self.joints,position=self.positions);sample.header.stamp=self.node.get_clock().now().to_msg()
        target = JointState(name=self.joints, position=getattr(self, 'target_positions', self.positions))
        target.header.stamp = sample.header.stamp
        self.targets.publish(target)
        if getattr(self, "publish_measured", True):
            if getattr(self, "omit_measured_finger", False):
                sample.name=sample.name[:-1];sample.position=sample.position[:-1]
            self.measured.publish(sample)

    def scene_response(self, request, response):
        response.scene.name = 'fixture'
        response.scene.robot_state.joint_state.name = self.joints
        response.scene.robot_state.joint_state.position = self.positions
        return response

    def prepare_replay(self, request, response):
        message = json.loads(request.parameters[0].value.string_value)
        self.preparations.append(message)
        response.results = [SetParametersResult(successful=True, reason=message['id'])]
        return response

    def native_goal(self, goal):
        if self.behavior == 'late_acceptance' or (self.behavior == 'second_late' and len(self.native_solutions) == 1):
            time.sleep(5.4)
        return GoalResponse.ACCEPT

    def native_execute(self, handle):
        self.native_solution = handle.request.solution
        self.native_solutions.append(self.native_solution)
        self.native_started.set()
        result = ExecuteTaskSolution.Result()
        if self.behavior == 'success' or (self.behavior in ('second_cancel','second_late') and len(self.native_solutions) == 1):
            result.error_code.val = 1
            handle.succeed()
            return result
        while not self.release.is_set():
            if handle.is_cancel_requested:
                self.native_canceled.set()
                if self.behavior != 'ignore_cancel':
                    break
            time.sleep(.02)
        if handle.is_cancel_requested:
            self.native_canceled.set()
            time.sleep(.3)
            result.error_code.val = -7
            handle.canceled()
        else:
            result.error_code.val = 1
            handle.succeed()
        return result

    def wait(self, future, timeout=10):
        end = time.monotonic() + timeout
        while not future.done() and time.monotonic() < end:
            time.sleep(.01)
        self.assertTrue(future.done(), 'No terminal ROS response')
        return future.result()

    def metadata(self):
        return json.loads(self.wait(self.info.call_async(Trigger.Request())).message)

    def goal(self, run='fixture'):
        body = '<root BTCPP_format="4"><BehaviorTree ID="fixture"><RebotGripper name="grip" arm="left" command="open"/></BehaviorTree></root>'
        return self.wait(self.client.send_goal_async(ExecuteTree.Goal(target_tree='fixture', payload=json.dumps({'run_id': run, 'xml': body}))))

    def tree_goal(self, leaf, run='fixture'):
        body = '<root BTCPP_format="4"><BehaviorTree ID="fixture">' + leaf + '</BehaviorTree></root>'
        return self.wait(self.client.send_goal_async(ExecuteTree.Goal(target_tree='fixture', payload=json.dumps({'run_id': run, 'xml': body}))))



class PlanningAdapter(PlanningAdapterFixture):
    def test_00_incompatible_warehouse_is_reported_without_crash(self):
        with sqlite3.connect(self.database) as db:
            db.execute('PRAGMA user_version=0')
        self.assertTrue(self.states.wait_for_service(timeout_sec=3))
        result = self.wait(self.states.call_async(Trigger.Request()))
        self.assertFalse(result.success)
        self.assertIn('error', json.loads(result.message))
        self.assertTrue(self.metadata()['ready'])

    def test_01_real_mtc_gripper_and_read_only_warehouse(self):
        self.assertTrue(self.states.wait_for_service(timeout_sec=3))
        states = self.wait(self.states.call_async(Trigger.Request()))
        self.assertTrue(states.success, states.message)
        self.assertEqual(json.loads(states.message)['states'], [])
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).hexdigest(), self.original_hash)
        handle = self.goal()
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertTrue(self.native_started.is_set())

    def test_02_cancel_waits_for_native_terminal(self):
        self.behavior = 'cancel_delayed'
        handle = self.goal()
        self.assertTrue(handle.accepted)
        self.assertTrue(self.native_started.wait(5))
        start = time.monotonic()
        self.wait(handle.cancel_goal_async())
        self.assertTrue(self.native_canceled.wait(3))
        self.assertTrue(self.metadata()['busy'])
        self.assertFalse(self.goal('overlap').accepted)
        result = self.wait(handle.get_result_async())
        self.assertEqual(result.status, 5)
        self.assertGreaterEqual(time.monotonic() - start, .29)
        self.assertFalse(self.metadata()['busy'])

    def test_03_late_native_acceptance_is_canceled_and_blocks_replacement(self):
        self.behavior = 'late_acceptance'
        handle = self.goal()
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), timeout=10)
        self.assertTrue(result.result.return_message.startswith('UNKNOWN:'), result.result.return_message)
        self.assertTrue(self.native_canceled.wait(3))
        self.assertTrue(self.metadata()['busy'])
        self.assertFalse(self.metadata()['ready'])
        self.assertFalse(self.goal('replacement').accepted)

    def test_04_unconfirmed_native_cancel_remains_unknown(self):
        self.behavior = 'ignore_cancel'
        handle = self.goal()
        self.assertTrue(handle.accepted)
        self.assertTrue(self.native_started.wait(5))
        self.wait(handle.cancel_goal_async())
        self.assertTrue(self.native_canceled.wait(3))
        result = self.wait(handle.get_result_async(), timeout=18)
        self.assertTrue(result.result.return_message.startswith('UNKNOWN:'), result.result.return_message)
        self.assertTrue(self.metadata()['busy'])
        self.assertFalse(self.metadata()['ready'])
        self.assertFalse(self.goal('replacement').accepted)


if __name__ == '__main__':
    unittest.main(verbosity=2)
