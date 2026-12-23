#!/usr/bin/env python3
"""Native MoveGroup/MTC/controller split test. Domain178/network-none only; no motors."""
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time
import unittest
import yaml
import rclpy
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from control_msgs.action import FollowJointTrajectory
from moveit_task_constructor_msgs.action import ExecuteTaskSolution
from moveit_task_constructor_msgs.msg import SubTrajectory
from sensor_msgs.msg import JointState
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from trajectory_smoke import URDF, SRDF, JOINTS

class NativeRoundtrip(unittest.TestCase):
    def test_real_mtc_preserves_continuous_timing_and_splits_selected_grippers(self):
        if os.environ.get('ROS_DOMAIN_ID') != '178':
            raise RuntimeError('Requires isolated domain178')
        rclpy.init()
        temporary = tempfile.TemporaryDirectory(prefix='native-teaching-')
        root = Path(temporary.name)
        node = rclpy.create_node('native_teaching_fixture')
        callbacks = ReentrantCallbackGroup()
        received = {}
        positions = dict(zip(JOINTS, [-.3,0.,0.,0.,0.,0.,-.2,.2]))
        def execute(side, handle):
            received[side] = handle.request.trajectory
            positions.update(zip(handle.request.trajectory.joint_names, handle.request.trajectory.points[-1].positions))
            handle.succeed()
            return FollowJointTrajectory.Result(error_code=0)
        names = {'physical_left_arm_controller': JOINTS[:6], 'physical_left_gripper_controller': JOINTS[6:]}
        servers = [ActionServer(node, FollowJointTrajectory, f'/{name}/follow_joint_trajectory',
                                lambda h, side=name: execute(side, h), goal_callback=lambda _: GoalResponse.ACCEPT,
                                cancel_callback=lambda _: CancelResponse.ACCEPT, callback_group=callbacks) for name in names]
        pub = node.create_publisher(JointState, '/joint_states', 10)
        def publish():
            msg = JointState(name=JOINTS, position=[positions[n] for n in JOINTS]);msg.header.stamp=node.get_clock().now().to_msg();pub.publish(msg)
        timer = node.create_timer(.02, publish, callback_group=callbacks)
        native = ActionClient(node, ExecuteTaskSolution, '/execute_task_solution', callback_group=callbacks)
        executor = MultiThreadedExecutor(num_threads=5);executor.add_node(node)
        thread = threading.Thread(target=executor.spin);thread.start()
        params = dict(robot_description=URDF, robot_description_semantic=SRDF, planning_pipelines=['ompl'],
                      default_planning_pipeline='ompl', capabilities='move_group/ExecuteTaskSolutionCapability',
                      allow_trajectory_execution=True, moveit_manage_controllers=False,
                      moveit_controller_manager='moveit_simple_controller_manager/MoveItSimpleControllerManager')
        params['ompl'] = dict(planning_plugins=['ompl_interface/OMPLPlanner'])
        params['moveit_simple_controller_manager'] = {'controller_names': list(names)}
        for name,joints in names.items():
            params['moveit_simple_controller_manager'][name] = dict(type='FollowJointTrajectory', action_ns='follow_joint_trajectory', default=True, joints=joints)
        config=root/'native.yaml';config.write_text(yaml.safe_dump({'move_group': {'ros__parameters': params}}))
        log=(root/'native.log').open('w+')
        process=subprocess.Popen(['/opt/ros/jazzy/lib/moveit_ros_move_group/move_group','--ros-args','--params-file',str(config)],stdout=log,stderr=subprocess.STDOUT)
        def wait(future,timeout=20):
            end=time.monotonic()+timeout
            while not future.done() and time.monotonic()<end:time.sleep(.01)
            self.assertTrue(future.done(),'No native terminal response')
            return future.result()
        try:
            self.assertTrue(native.wait_for_server(timeout_sec=10))
            time.sleep(.5)
            goal=ExecuteTaskSolution.Goal();sub=SubTrajectory()
            sub.execution_info.controller_names=list(names)
            sub.trajectory.joint_trajectory.joint_names=JOINTS
            sub.trajectory.joint_trajectory.header.frame_id='proof-header-is-not-protocol'
            for stamp,q,v in [(0.,[-.3,0.,0.,0.,0.,0.,-.2,.2],[0.]*8),
                              (1.,[0.,0.,0.,0.,0.,0.,-.3,.3],[.3,0.,0.,0.,0.,0.,-.1,.1]),
                              (2.,[.3,0.,0.,0.,0.,0.,-.4,.4],[0.]*8)]:
                point=JointTrajectoryPoint(positions=q,velocities=v,time_from_start=Duration(sec=int(stamp)))
                sub.trajectory.joint_trajectory.points.append(point)
            sub.scene_diff.is_diff = True
            sub.scene_diff.robot_state.is_diff = True
            sub.scene_diff.robot_state.joint_state.name = JOINTS
            sub.scene_diff.robot_state.joint_state.position = [.3,0.,0.,0.,0.,0.,-.4,.4]
            goal.solution.sub_trajectory=[sub]
            handle=wait(native.send_goal_async(goal));self.assertTrue(handle.accepted)
            result=wait(handle.get_result_async())
            self.assertEqual(result.status,4)
            self.assertEqual(result.result.error_code.val,1)
            self.assertEqual(set(received),set(names))
            arm=received['physical_left_arm_controller'];grip=received['physical_left_gripper_controller']
            self.assertEqual(arm.points[1].positions[0],0.)
            self.assertAlmostEqual(arm.points[1].velocities[0],.3)
            self.assertEqual(list(grip.points[0].positions),[-.2,.2])
            self.assertEqual(list(grip.points[-1].positions),[-.4,.4])
            self.assertEqual(list(grip.points[1].velocities),[-.1,.1])
            self.assertFalse(grip.points[1].accelerations)
            self.assertEqual(grip.points[-1].time_from_start.sec,2)
            self.assertNotEqual(grip.header.frame_id,'proof-header-is-not-protocol')
        finally:
            process.send_signal(signal.SIGINT)
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()
            print("Native MoveGroup teardown exit:",process.returncode, "(installed MoveIt destructor fault if -11)")
            executor.shutdown(timeout_sec=5);thread.join(timeout=5)
            for server in servers:server.destroy()
            node.destroy_node();rclpy.shutdown()
            log.seek(0);print(log.read());log.close();temporary.cleanup()

if __name__=='__main__':unittest.main(verbosity=2)
