"""Live acceptance: named mock joints, left/right motion and stale-input hold.

Run after mock.launch.py. This program never opens a hardware device.
"""
import argparse
import json
import math
import time
from pathlib import Path
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from moveit_msgs.srv import ApplyPlanningScene
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive
from geometry_msgs.msg import Pose


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--collisions-disabled", action="store_true")
    args = parser.parse_args()
    rclpy.init()
    node = Node('mock_acceptance')
    positions, status, samples = {}, {}, []
    def state_cb(msg):
        positions.update(zip(msg.name, msg.position))
        samples.append(time.monotonic())
    def status_cb(msg):
        status.clear()
        status.update(json.loads(msg.data))
    node.create_subscription(JointState, '/joint_states', state_cb, 10)
    node.create_subscription(String, '/vr/status', status_cb, 10)
    pub = node.create_publisher(String, '/vr/input', 10)
    def spin_for(seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=0.01)
    deadline = time.monotonic()+30
    while time.monotonic()<deadline and (len(positions)!=16 or not status or any(v is None for v in status.get('ik',{}).values())):
        spin_for(0.1)
    assert len(positions) == 16, (len(positions), positions)
    assert status.get('backend') == 'mock', status
    seq = {'left': time.time_ns(), 'right': time.time_ns()}
    def packet(side, grip, x=0.0):
        seq[side] += 1
        pub.publish(String(data=json.dumps(dict(side=side, seq=seq[side], timestamp=time.time(),
            tracking_valid=True, grip=grip, trigger=0.5, frame='robot',
            position=[x, 0, 0], quaternion=[0, 0, 0, 1]))))
    def service(name):
        c = node.create_client(Trigger, name)
        assert c.wait_for_service(timeout_sec=10), name
        f = c.call_async(Trigger.Request())
        rclpy.spin_until_future_complete(node, f, timeout_sec=5)
        assert f.done() and f.result().success, (name, f.result(), status)
    for side in seq:
        packet(side, False)
    spin_for(0.05)
    service('/vr/reset')
    service('/vr/arm')
    for side in seq:
        packet(side, False)
    spin_for(0.05)
    results = {}
    for side in seq:
        for released_side in seq:
            packet(released_side, False)
        spin_for(0.05)
        other = 'right' if side == 'left' else 'left'
        before = dict(positions)
        start = time.monotonic()
        while time.monotonic() - start < 3:
            elapsed = time.monotonic() - start
            packet(side, True, 0.025 * math.sin(elapsed * 0.6))
            packet(other, False)
            spin_for(1/30)
        change = max(abs(positions[f'{side}_joint{i}'] - before[f'{side}_joint{i}']) for i in range(1,7))
        other_change = max(abs(positions[f'{other}_joint{i}'] - before[f'{other}_joint{i}']) for i in range(1,7))
        assert change > 0.001, (side, change, status)
        assert other_change < 0.002, (other, other_change)
        # Stop publishing while feedback and JTC remain alive.
        spin_for(0.4)
        hold = dict(positions)
        spin_for(0.3)
        drift = max(abs(positions[k] - hold[k]) for k in hold)
        assert drift < 0.001, (drift, status)
        assert not status['allowed'][side], status
        results[side] = dict(motion_rad=change, other_arm_motion_rad=other_change, stale_hold_drift=drift)
        # Held grip after reconnection must not automatically resume.
        packet(side, True, 0.05)
        spin_for(0.05)
        assert not status['allowed'][side], status
        packet(side, False)
        spin_for(0.05)
    service('/vr/reset')
    # Publish a real obstacle into the shared planning scene, not a fabricated
    # fabricated IK status. Scene geometry is retained but no collision stop is configured.
    scene_client = node.create_client(ApplyPlanningScene, '/apply_planning_scene')
    assert scene_client.wait_for_service(timeout_sec=5)
    obstacle = CollisionObject()
    obstacle.id = 'acceptance_obstacle'
    obstacle.header.frame_id = 'left_link6'
    obstacle.primitives = [SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[0.2,0.2,0.2])]
    box_pose = Pose()
    box_pose.orientation.w = 1.0
    obstacle.primitive_poses = [box_pose]
    obstacle.operation = CollisionObject.ADD
    def apply(obj):
        req = ApplyPlanningScene.Request()
        req.scene.is_diff = True
        req.scene.world.collision_objects = [obj]
        future = scene_client.call_async(req)
        rclpy.spin_until_future_complete(node,future,timeout_sec=5)
        assert future.done() and future.result().success
    apply(obstacle)
    try:
        spin_for(1)
        assert status['mode'] != 'FAULT', status
        assert all(v in ('idle','tracking','no_target') for v in status['ik'].values()), status
        results['collision_checks_disabled_by_user'] = dict(status)
    finally:
        obstacle.operation = CollisionObject.REMOVE
        apply(obstacle)
        spin_for(0.5)
        service('/vr/reset')
        spin_for(0.15)
    results['joint_state_hz'] = (len(samples)-1)/(samples[-1]-samples[0])
    results['status'] = status
    Path('evidence').mkdir(exist_ok=True)
    Path('evidence/ros-acceptance.json').write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
