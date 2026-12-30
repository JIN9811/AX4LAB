"""Replay a saved MTC weighing plan in RViz, with no execution interfaces."""
import argparse
import copy
import json
import time
from pathlib import Path

import numpy as np
from rclpy.serialization import deserialize_message
from moveit_msgs.msg import AttachedCollisionObject, CollisionObject, DisplayRobotState, PlanningScene, RobotTrajectory
from grasp_place import matrix
from scan_motion import pose


def seconds(duration):
    return duration.sec + duration.nanosec / 1e9


class PlanReplay:
    """Display-only timeline: retain the planned joints and detach/regrasp events."""
    def __init__(self, folder):
        folder = Path(folder)
        request = json.loads((folder / 'request.json').read_text())
        report = json.loads((folder / 'result.json').read_text())
        if request['phase'] != 'weigh_transfer':
            raise ValueError('Expected a completed weighing continuation plan')
        self.side = request['side']
        self.initial = deserialize_message((folder / 'scene.cdr').read_bytes(), PlanningScene).robot_state
        self.values = dict(zip(self.initial.joint_state.name, self.initial.joint_state.position))
        self.attachment = copy.deepcopy(next(item for item in self.initial.attached_collision_objects
                                             if item.object.id == 'grasp_search_specimen'))
        choice = next(item for item in request['candidates'] if item['index'] == report['index'])
        routes = dict(zip(report['arm_stages'], [deserialize_message((folder / f'segment-{i}.cdr').read_bytes(), RobotTrajectory)
                                               for i in range(report['segments'])], strict=True))
        branch_ids = {item['id'] for item in report['mtc_graph']['stages'] if item.get('type') == 'SerialContainer'}
        branch = next(item for item in request['mtc']['branches'] if item['id'] in branch_ids)
        self.timeline, elapsed = [], 0.
        finger = self.values[self.side + '_gripper_joint1']
        for step in branch['stages']:
            target = step.get('target')
            if target in routes:
                trajectory = routes[target].joint_trajectory
                elapsed += .05
                start = seconds(trajectory.points[0].time_from_start)
                for point in trajectory.points:
                    self.timeline.append((elapsed + seconds(point.time_from_start) - start,
                                          dict(zip(trajectory.joint_names, point.positions)), None, target))
                elapsed = self.timeline[-1][0]
            elif target in ('scale_open', 'scale_close', 'table_open', 'table_close', 'open'):
                value = (choice['table_closed_finger'] if target == 'table_close' else
                         choice['closed_finger'] if target == 'scale_close' else request['open_finger'])
                # Joint goal is verified by native MTC. Interpolate for display only.
                for fraction in np.linspace(.05, 1., 20):
                    position = finger + float(fraction) * (value - finger)
                    self.timeline.append((elapsed + .6 * float(fraction),
                                          {self.side + f'_gripper_joint{i}': position for i in (1, 2)}, None, target))
                finger = value
                elapsed += .6
            elif step.get('operation') == 'read_weight':
                self.timeline.append((elapsed, {}, None, 'read_weight (virtual)'))
                elapsed += 1.5  # Virtual pause only; no scale command or fabricated reading.
            elif step.get('action') in ('scale_detach', 'scale_attach', 'table_detach', 'table_attach', 'detach'):
                action = step['action']
                attached = copy.deepcopy(self.attachment)
                def transform(field):
                    from scipy.spatial.transform import Rotation
                    result = np.eye(4)
                    result[:3, :3] = Rotation.from_quat(choice[field]['orientation']).as_matrix()
                    result[:3, 3] = choice[field]['position']
                    return result
                local = np.linalg.inv(matrix(attached.object.primitive_poses[0]))
                if action.endswith('_attach'):
                    key = 'table_grasp' if action == 'table_attach' else 'scale_regrasp'
                    frame = 'table_regrasp_pose' if action == 'table_attach' else 'scale_regrasp_pose'
                    if frame in choice:
                        attached.object.pose = pose(np.linalg.inv(transform(key)) @ transform(frame) @ local)
                else:
                    world = transform({'table_detach':'table_settled_pose', 'scale_detach':'scale_settled_pose',
                                       'detach':'object_settled_pose'}[action])
                    attached.link_name = 'world'
                    attached.object.header.frame_id = 'world'
                    attached.object.pose = pose(world @ local)
                    attached.touch_links = []
                self.timeline.append((elapsed, {}, attached, action))
        self.duration = elapsed
        self.index = 0

    def initial_message(self):
        self.initial.is_diff = False
        return DisplayRobotState(state=copy.deepcopy(self.initial))

    def sample(self, elapsed):
        changes = []
        stage = ''
        while self.index < len(self.timeline) and self.timeline[self.index][0] <= elapsed:
            _, values, attached, stage = self.timeline[self.index]
            self.values.update(values)
            if attached is not None:
                removal = AttachedCollisionObject()
                removal.object.id = attached.object.id
                removal.object.operation = CollisionObject.REMOVE
                changes.extend([removal, copy.deepcopy(attached)])
            self.index += 1
        message = DisplayRobotState()
        message.state.is_diff = True
        message.state.joint_state.header.frame_id = 'world'
        message.state.joint_state.name = list(self.values)
        message.state.joint_state.position = list(self.values.values())
        message.state.attached_collision_objects = changes
        return message, stage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    import rclpy
    rclpy.init()
    node = rclpy.create_node('mtc_virtual_replay')
    publisher = node.create_publisher(DisplayRobotState, '/scale_replay/display_state', 10)
    try:
        replay = PlanReplay(args.folder)
        deadline = time.monotonic() + 5
        while publisher.get_subscription_count() == 0 and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.1)
        publisher.publish(replay.initial_message())
        time.sleep(.2)
        start = time.monotonic()
        previous = None
        while time.monotonic() - start <= replay.duration + .2:
            message, stage = replay.sample(time.monotonic() - start)
            publisher.publish(message)
            if stage and stage != previous:
                print(stage, flush=True)
                previous = stage
            time.sleep(.05)
        print(f'Virtual replay complete ({replay.duration:.1f}s); no hardware commands', flush=True)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
