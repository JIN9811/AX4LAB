"""Home-zero regression through the actual VR -> IK -> mock JTC path.

Use a fresh, isolated mock graph. No Quest adapter may publish on this graph.
The feasible target is derived with MoveIt's FK, independently of Pinocchio IK.
"""
import json
import argparse
import os
import math
import time
from collections import Counter
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
import rclpy
from rclpy.node import Node
from rclpy.time import Time
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from moveit_msgs.srv import GetPositionFK
from trajectory_msgs.msg import JointTrajectory
from tf2_ros import Buffer, TransformListener


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--step-response', action='store_true', help='Measure a fixed reachable target from home')
    args = parser.parse_args()
    assert os.environ.get('ROS_DOMAIN_ID') == '74', 'Use the isolated mock test domain74'
    rclpy.init()
    node = Node('home_motion_acceptance')
    sides = ('left', 'right')
    positions, status, counts, trajectories = {}, {}, Counter(), []
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    node.create_subscription(JointState, '/joint_states', lambda m: positions.update(zip(m.name, m.position)), 10)
    def report(m):
        status.clear()
        status.update(json.loads(m.data))
        for s, code in status['ik'].items(): counts[f'{s}:{code}'] += 1
    node.create_subscription(String, '/vr/status', report, 10)
    for s in sides:
        node.create_subscription(JointTrajectory, f'/{s}_arm_controller/joint_trajectory',
                                 lambda m: trajectories.append(m), 10)
    pub = node.create_publisher(String, '/vr/input', 10)
    def spin(seconds):
        until = time.monotonic()+seconds
        while time.monotonic()<until: rclpy.spin_once(node, timeout_sec=.002)
    def call(client, request):
        assert client.wait_for_service(timeout_sec=30)
        future = client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=5)
        assert future.done()
        return future.result()
    def mode(name):
        assert call(node.create_client(Trigger, name), Trigger.Request()).success, status
    def tcp(side):
        t = buffer.lookup_transform(f'{side}_base_link', f'{side}_tcp', Time()).transform
        return np.array([t.translation.x, t.translation.y, t.translation.z]), Rotation.from_quat(
            [t.rotation.x, t.rotation.y, t.rotation.z, t.rotation.w])
    deadline = time.monotonic()+30
    while time.monotonic()<deadline and (len(positions)!=16 or not status or
            not all(buffer.can_transform(f'{s}_base_link', f'{s}_tcp', Time()) for s in sides)):
        spin(.1)
    assert len(positions)==16 and status['backend']=='mock', status
    assert max(abs(positions[f'{s}_joint{i}']) for s in sides for i in range(1,7))<1e-9, 'must start from home0'
    origins = {s: tcp(s) for s in sides}
    goals = {}
    fk = node.create_client(GetPositionFK, '/compute_fk')
    for s in sides:
        req = GetPositionFK.Request()
        req.header.frame_id = f'{s}_base_link'
        req.fk_link_names = [f'{s}_tcp']
        req.robot_state.joint_state.name = list(positions)
        req.robot_state.joint_state.position = [0. for _ in positions]
        for i, value in ((2,.10), (3,.20)):
            req.robot_state.joint_state.position[req.robot_state.joint_state.name.index(f'{s}_joint{i}')] = value
        res = call(fk, req)
        assert res.error_code.val==1
        p = res.pose_stamped[0].pose
        goals[s] = np.array([p.position.x,p.position.y,p.position.z]), Rotation.from_quat(
            [p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w])
    seq = time.time_ns()
    def packet(side, grip, factor):
        nonlocal seq
        seq += 1
        origin, origin_r = origins[side]
        goal, goal_r = goals[side]
        # Relative translation and rotation are both unscaled.
        rotation = Rotation.from_rotvec(factor*(goal_r*origin_r.inv()).as_rotvec())
        pub.publish(String(data=json.dumps(dict(side=side,seq=seq,timestamp=time.time(),
            tracking_valid=True,grip=grip,trigger=.5,frame='robot',
            position=(factor*(goal-origin)).tolist(),quaternion=rotation.as_quat().tolist()))))
    try:
        for _ in range(20):
            for s in sides: packet(s,False,0.)
            spin(1/60)
        mode('/vr/reset'); mode('/vr/arm')
        # Reset deliberately clears the input lease; release before engaging.
        for _ in range(10):
            for s in sides: packet(s,False,0.)
            spin(1/60)
        for _ in range(15):
            for s in sides: packet(s,True,0.)
            spin(1/60)
        counts.clear()
        start = time.monotonic()
        samples = []
        tracking = {s: [] for s in sides}
        reached = {}
        duration = 3 if args.step_response else 38
        while time.monotonic()-start<duration:
            elapsed = time.monotonic()-start
            factor = (1. if args.step_response else elapsed/4 if elapsed<4 else
                      1+.15*math.sin((elapsed-4)*2*math.pi/6) if elapsed<34 else 1.)
            for s in sides: packet(s,True,factor)
            spin(1/60)
            assert status['mode']=='TELEOP' and all(status['allowed'].values()), json.dumps(status)
            samples.append(dict(positions))
            if args.step_response or elapsed>5:
                for s in sides:
                    p,r=tcp(s)
                    target=origins[s][0]+factor*(goals[s][0]-origins[s][0])
                    target_r=Rotation.from_rotvec(factor*(goals[s][1]*origins[s][1].inv()).as_rotvec())*origins[s][1]
                    tracking[s].append((float(np.linalg.norm(p-target)),float((r*target_r.inv()).magnitude())))
                    if tracking[s][-1][0]<.002 and tracking[s][-1][1]<.02:
                        reached.setdefault(s, elapsed)
        result = {'initial_state':'official home, all 12 arm joints zero',
                  'duration_s':duration, 'repeated_motion_s':0 if args.step_response else 30,
                  'goal_joint2_rad':.10, 'goal_joint3_rad':.20,
                  'ik_status_counts':dict(counts)}
        for s in sides:
            p,r = tcp(s)
            pos_error = np.linalg.norm(p-goals[s][0])
            rot_error = (r*goals[s][1].inv()).magnitude()
            excursion = max(abs(positions[f'{s}_joint{i}']) for i in range(1,7))
            assert excursion>.05, (s,excursion,status)
            assert pos_error<.002 and rot_error<.02, (s,pos_error,rot_error,positions,status)
            assert min(row[f'{s}_joint{i}'] for row in samples for i in (2,3))>=-1e-8
            if not args.step_response:
                assert max(e[0] for e in tracking[s])<.006 and max(e[1] for e in tracking[s])<.03, (s, tracking[s][-1])
            result[s] = {'max_joint_displacement_rad':excursion,
                         'max_tracking_position_error_m':max(e[0] for e in tracking[s]),
                         'max_tracking_rotation_error_rad':max(e[1] for e in tracking[s]),
                         'final_tcp_error_m':float(pos_error), 'final_rotation_error_rad':float(rot_error)}
        full = [m for m in trajectories if len(m.points)==1]
        assert len(full)>(100 if args.step_response else 1000)
        result['trajectory_count'] = len(full)
        assert all(not p.velocities and not p.accelerations for m in full for p in m.points)
        for s in sides: packet(s,False,1.)
        spin(.3); held = dict(positions); spin(.3)
        result['release_drift_rad'] = max(abs(positions[k]-held[k]) for k in held)
        assert result['release_drift_rad']<.001
        if args.step_response: result['time_to_goal_s'] = reached
        path = 'evidence/arm-speed.json' if args.step_response else 'evidence/home-motion.json'
        Path(path).write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result,indent=2),flush=True)
        if args.step_response:
            assert len(reached)==2 and max(reached.values())<.6, 'Small reachable target should settle within 0.6s'
    finally:
        for s in sides: packet(s,False,1.)
        spin(.1); mode('/vr/reset')
        node.destroy_node(); rclpy.shutdown()


if __name__=='__main__': main()
