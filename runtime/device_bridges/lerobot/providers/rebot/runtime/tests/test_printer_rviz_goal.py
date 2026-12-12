"""Regression coverage for per-arm observation goal verification."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("rclpy")
from geometry_msgs.msg import Pose
from visualization_msgs.msg import InteractiveMarkerPose, InteractiveMarkerUpdate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from printer_rviz_goal import goal_update_matches, waypoint_joints


def pose(x=0., sign=1.):
    result = Pose()
    result.position.x = x
    result.orientation.w = sign
    return result


def test_requires_native_update_of_both_goals_and_checks_stationary_arm():
    right, left = "EE:goal_right_tcp", "EE:goal_left_tcp"
    target = pose(.4)
    baseline = {right: pose(), left: pose(.2)}
    feedback_echo = InteractiveMarkerPose(name=right, pose=target)
    update = InteractiveMarkerUpdate(seq_num=11, type=InteractiveMarkerUpdate.UPDATE, poses=[feedback_echo])
    assert not goal_update_matches(update, 10, right, target, baseline)
    update.poses.append(InteractiveMarkerPose(name=left, pose=pose(.2, -1.)))
    assert goal_update_matches(update, 10, right, target, baseline)
    assert not goal_update_matches(update, 11, right, target, baseline)
    update.poses[-1].pose.position.x += .001
    with pytest.raises(RuntimeError, match="other goal"):
        goal_update_matches(update, 10, right, target, baseline)


def test_incomplete_arm_trajectory_cannot_create_zero_filled_fk():
    names = [f"right_joint{i}" for i in range(1, 7)]
    path = NS(joint_trajectory=NS(joint_names=names, points=[NS(positions=[.0] * 6)]))
    assert list(waypoint_joints(path, "right")) == names
    with pytest.raises(ValueError):
        waypoint_joints(path, "left")
    path.joint_trajectory.points[0].positions[-1] = float("nan")
    with pytest.raises(ValueError):
        waypoint_joints(path, "right")


@pytest.mark.parametrize(("visible", "echo_only"), [
    (("left", "right"), False), (("right",), False), (("right",), True),
])
def test_one_shot_transport_and_already_confirmed_goal(monkeypatch, visible, echo_only):
    from threading import Thread
    from uuid import uuid4
    from xml.etree import ElementTree

    from moveit_msgs.msg import RobotTrajectory
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from trajectory_msgs.msg import JointTrajectoryPoint
    from visualization_msgs.msg import InteractiveMarker, InteractiveMarkerFeedback
    from visualization_msgs.srv import GetInteractiveMarkers

    import printer_rviz_goal as preview

    # Unique service/topic names keep the simulated display isolated from RViz.
    ns = "/test_printer_goal_" + uuid4().hex
    monkeypatch.setattr(preview, "MARKERS", ns)
    context = Context()
    context.init(args=[])
    node = Node("mock_rviz", context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    publisher = node.create_publisher(InteractiveMarkerUpdate, ns + "/update", 10)
    markers = {}
    published = []
    seq = 0
    for side in visible:
        marker = InteractiveMarker(name=f"EE:goal_{side}_tcp", pose=pose())
        marker.header.frame_id = "world"
        markers[marker.name] = marker

    def read(_request, response):
        response.sequence_number = seq
        response.markers = list(markers.values())
        return response

    def refresh():
        nonlocal seq
        seq += 1
        poses = [InteractiveMarkerPose(name=m.name, pose=m.pose, header=m.header) for m in markers.values()]
        publisher.publish(InteractiveMarkerUpdate(type=InteractiveMarkerUpdate.UPDATE,
                                                  seq_num=seq, poses=poses))

    def receive(feedback):
        published.append(feedback.marker_name)
        markers[feedback.marker_name].pose = feedback.pose
        refresh()

    if not echo_only:
        node.create_timer(.05, refresh)

    node.create_subscription(InteractiveMarkerFeedback, ns + "/feedback", receive, 10)
    node.create_service(GetInteractiveMarkers, ns + "/get_interactive_markers", read)
    spin = Thread(target=executor.spin)
    spin.start()
    try:
        model = ElementTree.fromstring("""<robot><joint name="tip" type="fixed"><parent link="world"/>
                <child link="right_tcp"/><origin xyz="0.18 -0.21 0.42"/></joint></robot>""")
        trajectory = RobotTrajectory()
        trajectory.joint_trajectory.joint_names = [f"right_joint{i}" for i in range(1, 7)]
        trajectory.joint_trajectory.points = [JointTrajectoryPoint(positions=[0.] * 6)]
        if echo_only:
            with pytest.raises(RuntimeError, match="timeout"):
                preview.set_observation_query_goal(trajectory, "right", model, timeout=1.)
        else:
            for _ in range(2):
                result = preview.set_observation_query_goal(trajectory, "right", model, timeout=4.)
                assert result["confirmed"] and result["position_error_mm"] == 0.
        assert published == ["EE:goal_right_tcp"]
    finally:
        executor.shutdown()
        spin.join()
        node.destroy_node()
        context.shutdown()
