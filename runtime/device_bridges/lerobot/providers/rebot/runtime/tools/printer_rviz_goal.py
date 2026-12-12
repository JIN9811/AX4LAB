"""Set one native RViz Query Goal from a planned observation endpoint."""
import argparse
import json
import math
import time
import uuid
from collections import deque
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
from geometry_msgs.msg import Point, Pose, Quaternion
from moveit_msgs.msg import RobotTrajectory
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.serialization import deserialize_message
from scipy.spatial.transform import Rotation
from visualization_msgs.msg import InteractiveMarkerFeedback, InteractiveMarkerUpdate
from visualization_msgs.srv import GetInteractiveMarkers

from rebot_vr_mock.grasp_geometry import fk


MARKERS = "/rviz_moveit_motion_planning_display/robot_interaction_interactive_marker_topic"


def waypoint_joints(trajectory, side):
    if side not in ("right", "left"):
        raise ValueError("Select left or right arm")
    path = trajectory.joint_trajectory
    names = list(path.joint_names)
    required = {f"{side}_joint{i}" for i in range(1, 7)}
    if not path.points or len(set(names)) != len(names) or not required.issubset(names):
        raise ValueError(f"Missing or duplicate observation joints for the {side} arm")
    values = path.points[-1].positions
    if len(values) != len(names) or not all(map(math.isfinite, values)):
        raise ValueError("Invalid observation endpoint joint positions")
    return dict(zip(names, values))


def pose_error(a, b):
    def translation(p):
        return np.array([p.position.x, p.position.y, p.position.z])

    def rotation(p):
        q = p.orientation
        return Rotation.from_quat([q.x, q.y, q.z, q.w])

    return (float(np.linalg.norm(translation(a) - translation(b))),
            float((rotation(a).inv() * rotation(b)).magnitude()))


def goals_match(poses, selected, target, baseline):
    if not baseline.keys() <= poses.keys():
        return False
    for name, previous in baseline.items():
        if name != selected:
            displacement, angle = pose_error(poses[name], previous)
            if displacement > 1e-7 or angle > 1e-7:
                raise RuntimeError(f"RViz other goal {name} changed during preview")
    displacement, angle = pose_error(poses[selected], target)
    return displacement <= .0005 and angle <= math.radians(.1)


def goal_update_matches(update, baseline_sequence, selected, target, baseline):
    if update.seq_num <= baseline_sequence or update.type != InteractiveMarkerUpdate.UPDATE:
        return False
    poses = {p.name: p.pose for p in (*update.markers, *update.poses)
             if p.header.frame_id in ("", "world")}
    return goals_match(poses, selected, target, baseline)


def set_observation_query_goal(trajectory, side, model, *, timeout=12.0):
    """Return native TCP readback in world for the selected visible Query Goal.

    This one-shot client owns its ROS context and can run on a worker thread.
    No display means an exception for the plan-only caller to handle.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("RViz confirmation timeout must be positive and finite")
    transform = fk(model, waypoint_joints(trajectory, side))[side + "_tcp"]
    x, y, z = map(float, transform[:3, 3])
    qx, qy, qz, qw = map(float, Rotation.from_matrix(transform[:3, :3]).as_quat())
    target = Pose(position=Point(x=x, y=y, z=z), orientation=Quaternion(x=qx, y=qy, z=qz, w=qw))
    selected = "EE:goal_" + side + "_tcp"
    deadline = time.monotonic() + timeout
    context = Context()
    context.init(args=[], initialize_logging=False)
    try:
        node = Node("printer_rviz_goal_" + uuid.uuid4().hex[:10], context=context,
                    start_parameter_services=False, enable_rosout=False, use_global_arguments=False)
        executor = SingleThreadedExecutor(context=context)
        try:
            executor.add_node(node)
            service = node.create_client(GetInteractiveMarkers, MARKERS + "/get_interactive_markers")
            publisher = node.create_publisher(InteractiveMarkerFeedback, MARKERS + "/feedback", 10)
            updates = deque(maxlen=100)
            node.create_subscription(InteractiveMarkerUpdate, MARKERS + "/update", lambda msg: updates.append(msg), 10)

            def spin():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("Native RViz observation Query Goal could not be confirmed before timeout")
                executor.spin_once(timeout_sec=min(.1, remaining))

            def snapshot():
                reply = service.call_async(GetInteractiveMarkers.Request())
                while not reply.done():
                    spin()
                state = reply.result()
                poses = {m.name: m.pose for m in state.markers
                         if m.name.startswith("EE:goal_") and m.header.frame_id == "world"}
                if selected not in poses:
                    raise RuntimeError(f"RViz must show the {side} arm Query Goal marker in world")
                return state.sequence_number, poses

            while not service.service_is_ready() or not publisher.get_subscription_count():
                spin()
            seq, initial = snapshot()
            already_set = goals_match(initial, selected, target, initial)
            if not already_set:
                message = InteractiveMarkerFeedback(marker_name=selected, control_name="move",
                                                    client_id=node.get_name(),
                                                    event_type=InteractiveMarkerFeedback.POSE_UPDATE, pose=target)
                message.header.frame_id = "world"
                message.header.stamp = node.get_clock().now().to_msg()
                publisher.publish(message)
            # With two arms, the full refresh distinguishes MoveIt's robot state
            # from a reflected single-marker feedback. A single-arm display needs
            # one additional refresh after the possible echo.
            required = int(not already_set) + int(len(initial) == 1)
            matches = 0
            while matches < required:
                if not updates:
                    spin()
                    continue
                update = updates.popleft()
                if update.seq_num <= seq or update.type != InteractiveMarkerUpdate.UPDATE:
                    continue
                if goal_update_matches(update, seq, selected, target, initial):
                    matches += 1
                else:
                    matches = 0
                seq = update.seq_num
            _, confirmed = snapshot()
            if not goals_match(confirmed, selected, target, initial):
                raise RuntimeError("RViz Query Goal readback disagrees with observation endpoint")
            actual = confirmed[selected]
            displacement, angle = pose_error(actual, target)
            return {"side": side, "frame_id": "world", "marker": selected,
                    "position": [actual.position.x, actual.position.y, actual.position.z],
                    "orientation_xyzw": [actual.orientation.x, actual.orientation.y,
                                         actual.orientation.z, actual.orientation.w],
                    "position_error_mm": displacement * 1000, "rotation_error_deg": math.degrees(angle),
                    "confirmed": True}
        finally:
            executor.shutdown()
            node.destroy_node()
    finally:
        context.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trajectory", type=Path, required=True, help="Serialized observation RobotTrajectory CDR")
    parser.add_argument("--urdf", type=Path, required=True)
    parser.add_argument("--side", choices=["left", "right"], required=True)
    args = parser.parse_args()
    trajectory = deserialize_message(args.trajectory.read_bytes(), RobotTrajectory)
    print(json.dumps(set_observation_query_goal(trajectory, args.side, ElementTree.parse(args.urdf).getroot())))
