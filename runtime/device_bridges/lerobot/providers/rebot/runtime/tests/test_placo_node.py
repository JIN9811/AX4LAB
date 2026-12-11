"""Real ROS message boundary: malformed/stale inputs cannot become joint commands."""
from pathlib import Path
import importlib.util
import time
import pytest
import yaml

pytest.importorskip('rclpy')
pytestmark=pytest.mark.skipif(importlib.util.find_spec('placo') is None, reason='requires Placo runtime')
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def bridge(tmp_path,monkeypatch):
    import rclpy
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.moveit_config import load_moveit_config
    from rebot_vr_mock.placo_node import PlacoPoseBridge
    monkeypatch.setenv('ROS_DOMAIN_ID','179')
    share=ROOT/'src/rebot_vr_mock';urdf,srdf=build_model(share/'vendor')
    params=dict(robot_description=urdf,robot_description_semantic=srdf,command_duration_s=.02)
    params.update(load_moveit_config(share/'config/seeed'))
    config=tmp_path/'params.yaml';config.write_text(yaml.safe_dump({'/**':{'ros__parameters':params}}))
    rclpy.init(args=['--ros-args','--params-file',str(config)])
    node=PlacoPoseBridge()
    yield node
    node.destroy_node();rclpy.shutdown()

@pytest.mark.parametrize('invalid',[None,'target_age','feedback_age','wrong_frame','quaternion','joint_bounds'])
def test_ros_target_only_publishes_bounded_named_solution_for_fresh_valid_data(bridge,invalid):
    import rclpy
    from sensor_msgs.msg import JointState
    from geometry_msgs.msg import PoseStamped
    from scipy.spatial.transform import Rotation
    got=[]
    sub=bridge.create_subscription(JointState,'/left/ik_targets',got.append,10)
    feedback=JointState();feedback.header.stamp=bridge.get_clock().now().to_msg()
    feedback.name=list(bridge.solvers['left'].joint_names);feedback.position=[0.]*len(feedback.name)
    if invalid=='feedback_age':feedback.header.stamp.sec-=1
    if invalid=='joint_bounds':feedback.position[feedback.name.index('left_joint2')]=-1.
    bridge.on_feedback(feedback)
    target=PoseStamped();target.header.stamp=bridge.get_clock().now().to_msg();target.header.frame_id='left_base_link'
    ik=bridge.solvers['left'];world=ik.forward(dict.fromkeys(ik.joint_names,0.));world[0,3]-=.02
    base=__import__('numpy').linalg.inv(bridge.mounts['left'])@world
    target.pose.position.x,target.pose.position.y,target.pose.position.z=map(float,base[:3,3])
    q=Rotation.from_matrix(base[:3,:3]).as_quat()
    target.pose.orientation.x,target.pose.orientation.y,target.pose.orientation.z,target.pose.orientation.w=map(float,q)
    if invalid=='target_age':target.header.stamp.sec-=1
    if invalid=='wrong_frame':target.header.frame_id='right_base_link'
    if invalid=='quaternion':target.pose.orientation.w=20.
    bridge.on_target('left',target)
    end=time.monotonic()+1
    while not got and time.monotonic()<end:rclpy.spin_once(bridge,timeout_sec=.02)
    assert len(got)==1
    assert got[0].header==target.header
    assert got[0].name==list(ik.arm_names)
    if invalid:assert not got[0].position
    else:
        assert len(got[0].position)==6
        assert all(abs(v) <= ik.velocities[n]*ik.dt+1e-6
                   for n,v in zip(got[0].name,got[0].position))
        assert any(abs(v)>1e-6 for v in got[0].position)
