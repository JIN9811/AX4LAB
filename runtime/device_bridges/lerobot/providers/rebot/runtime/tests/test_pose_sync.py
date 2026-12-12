"""Reseed a running virtual controller; no CAN or torque commands in these tests."""
import json
from pathlib import Path
import time
import pytest
import yaml
pytest.importorskip('rclpy')
import rclpy
from sensor_msgs.msg import JointState
from std_srvs.srv import Trigger
from rebot_vr_mock.control import Pose
from rebot_vr_mock.model import build_model
from rebot_vr_mock.ros_node import MockSupervisor


@pytest.fixture
def node(tmp_path):
    urdf=build_model(Path(__file__).parents[1]/'src/rebot_vr_mock/vendor')[0]
    params={'robot_description':urdf}
    for side in ('left','right'):
        for i in (1,2):params[f'robot_description_planning.joint_limits.{side}_gripper_joint{i}.max_velocity']=.1
    config=tmp_path/'params.yaml';config.write_text(yaml.safe_dump({'/**':{'ros__parameters':params}}))
    rclpy.init(args=['--ros-args','--params-file',str(config)])
    n=MockSupervisor()
    yield n
    n.destroy_node();rclpy.shutdown()


def state(node,arm=.2):
    msg=JointState();msg.header.stamp=node.get_clock().now().to_msg()
    for side in ('left','right'):
        msg.name.extend([f'{side}_joint{i}' for i in range(1,7)]+[f'{side}_gripper_joint{i}' for i in (1,2)])
        msg.position.extend([arm,.3,.2,.1,.2,.1,.02,.0286])
    return msg


def test_live_sync_replaces_old_virtual_pose_and_clears_ik_clutch(node):
    node.on_state(state(node,.7))
    measured=state(node,.2)
    node.on_measured_state(measured)
    node.raw['left']=(time.monotonic(),(.7,)*6)
    node.targets['left']=Pose((0.,0.,0.),(0.,0.,0.,1.))
    node.clutches['left'].engage(node.targets['left'],node.targets['left'])
    response=node.synchronize(None,Trigger.Response())
    assert response.success
    assert not node.raw and not node.targets and node.clutches['left'].origin is None
    assert not node.mode('TELEOP',Trigger.Response()).success
    published={}
    node.publish_target=lambda side,names,values,pub:published.update(zip(names,values))
    node.tick()
    assert published['left_joint1']==pytest.approx(.2)
    assert published['right_gripper_joint2']==pytest.approx(.0286)
    assert node.sync_state=='pending'  # Publication is not controller acknowledgement.
    measured.header.stamp=node.get_clock().now().to_msg()
    node.on_state(measured);node.tick()
    assert node.sync_state=='ready'
    assert node.supervisor.mode=='HOLD'
    assert not node.raw and node.engaged_at['left']==float('inf')
    assert not node.mode('TELEOP',Trigger.Response()).success
    assert node.complete_sync(None,Trigger.Response()).success
    assert node.sync_state=='active'


@pytest.mark.parametrize('problem',['missing','stale','nan','duplicate'])
def test_bad_measurements_do_not_seed_or_unlock(node,problem):
    msg=state(node)
    if problem=='missing':msg.name.pop();msg.position.pop()
    if problem=='stale':msg.header.stamp.sec-=1
    if problem=='nan':msg.position[0]=float('nan')
    if problem=='duplicate':msg.name[-1]=msg.name[0]
    node.on_measured_state(msg)
    response=node.synchronize(None,Trigger.Response())
    assert not response.success and node.sync_state=='failed'
    assert not node.mode('TELEOP',Trigger.Response()).success


def test_sync_requires_current_measurement_and_controller_feedback(node,monkeypatch):
    node.on_measured_state(state(node));assert node.synchronize(None,Trigger.Response()).success
    monkeypatch.setattr(time,'monotonic',lambda:node.sync_started+2.1)
    node.tick()
    assert node.sync_state=='failed'
    assert not node.mode('TELEOP',Trigger.Response()).success


@pytest.mark.parametrize('offset',[-.008,-.1])
def test_encoder_limit_offset_projects_virtual_only(node,offset):
    msg=state(node);msg.position[1]=offset
    node.on_measured_state(msg);assert node.synchronize(None,Trigger.Response()).success
    assert node.sync_targets['left_joint2']==0.
    assert msg.position[1]==offset
    assert node.sync_adjusted['left_joint2']==pytest.approx(-offset)


@pytest.mark.parametrize('changed',['measured','virtual'])
def test_activation_allows_measured_drift_but_rejects_changed_virtual_target(node,changed):
    node.on_measured_state(state(node));assert node.synchronize(None,Trigger.Response()).success
    node.on_state(state(node));node.tick();assert node.sync_state=='ready'
    if changed=='measured':node.on_measured_state(state(node,.4))
    else:node.on_state(state(node,.4))
    result=node.complete_sync(None,Trigger.Response())
    assert result.success == (changed=='measured')
    assert node.sync_state == ('active' if changed=='measured' else 'failed')


def test_vr_trigger_open_matches_measured_full_open_preset(node):
    from rebot_vr_mock.hardware_observation import positions_to_joints
    from rebot_vr_mock.gripper_width import open_position
    from rebot_vr_mock.hardware_sink import OutputLease
    for side in ('left','right'):
        measured=positions_to_joints(side,[0.]*6+[open_position(side)])[1][6]
        assert node.gripper_ranges[side]==pytest.approx((0.,measured))
    lease=OutputLease()
    lease.reference({s:[0.,.1,.2,0.,0.,0.,node.gripper_ranges[s][1]] for s in ('left','right')},1.)
    assert all(v[6]==pytest.approx(open_position(side)) for side,v in lease.values.items())
