"""Read-only acceptance check of real feedback in the isolated observation graph."""
import json
import argparse
import math
import os
import time
from pathlib import Path

import rclpy
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from moveit_msgs.srv import GetPlanningScene
from moveit_msgs.msg import PlanningSceneComponents
from rcl_interfaces.srv import GetParameters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1]/'evidence/hardware-observation.json')
    args = parser.parse_args()
    assert os.environ.get('ROS_DOMAIN_ID') == '75', 'Use the observation domain, not mock/control'
    rclpy.init()
    node = rclpy.create_node('hardware_observation_acceptance')
    samples, statuses = [], []
    node.create_subscription(JointState, '/joint_states', lambda msg: samples.append((time.monotonic(), msg)), 100)
    node.create_subscription(String, '/hardware_observation/status', lambda msg: statuses.append(json.loads(msg.data)), 10)
    deadline = time.monotonic()+15
    while (len(samples) < 60 or not statuses) and time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=.05)
    assert len(samples) >= 60 and statuses, 'Missing sustained hardware feedback'
    expected = {f'{s}_{j}' for s in ('left','right') for j in
                [*(f'joint{i}' for i in range(1,7)), 'gripper_joint1', 'gripper_joint2']}
    assert all(set(msg.name) == expected and len(msg.position) == 16 and
               all(math.isfinite(v) for v in msg.position) for _,msg in samples)
    assert not statuses[-1]['errors'], statuses[-1]
    names = node.get_node_names()
    assert not {'controller_manager', 'vr_supervisor', 'pinocchio_pose_bridge'}.intersection(names), names
    client = node.create_client(GetParameters, '/move_group/get_parameters')
    assert client.wait_for_service(timeout_sec=10)
    future = client.call_async(GetParameters.Request(names=['allow_trajectory_execution']))
    rclpy.spin_until_future_complete(node, future, timeout_sec=5)
    assert future.done() and future.result().values[0].type == 1 and not future.result().values[0].bool_value
    scene = node.create_client(GetPlanningScene, '/get_planning_scene')
    assert scene.wait_for_service(timeout_sec=10)
    future = scene.call_async(GetPlanningScene.Request(components=PlanningSceneComponents(
        components=PlanningSceneComponents.ROBOT_STATE)))
    rclpy.spin_until_future_complete(node, future, timeout_sec=5)
    assert future.done() and future.result() is not None
    state = future.result().scene.robot_state.joint_state
    moveit = dict(zip(state.name, state.position))
    assert expected.issubset(moveit), 'MoveIt lacks measured joints'
    measured = dict(zip(samples[-1][1].name, samples[-1][1].position))
    # Account for asynchronous service/topic sampling; use nearest recent reading.
    best_error = min(max(abs(moveit[n]-v) for n,v in zip(msg.name,msg.position)) for _,msg in samples[-10:])
    assert best_error < .005, f'MoveIt is not following feedback: {best_error}'
    result = {'samples': len(samples), 'effective_feedback_hz': (len(samples)-1)/(samples[-1][0]-samples[0][0]),
              'last_measured_positions': measured, 'moveit_positions': moveit,
              'nearest_sample_max_difference': best_error, 'observer_status': statuses[-1],
              'nodes': sorted(names), 'allow_trajectory_execution': False,
              'motion_commands_sent_by_test': False}
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(f'PASS: {len(samples)} physical samples, {result["effective_feedback_hz"]:.2f} Hz, MoveIt difference {best_error:.6g}')
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
