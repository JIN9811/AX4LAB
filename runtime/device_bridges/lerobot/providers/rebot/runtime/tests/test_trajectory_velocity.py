import time
from types import SimpleNamespace as NS
import pytest
from sensor_msgs.msg import JointState
from test_no_bulk_release import node,tick,assert_no_release
from test_release_hold import vr

OPTIONS=dict(preserve_planning_support=True,trajectory_velocity=True,command_interpolation='linear',command_interpolation_duration_s=1/30)
def sample(n,velocity=None):
 m=JointState();m.header.stamp=n.get_clock().now().to_msg()
 m.name=[f'left_joint{i}' for i in range(1,7)]
 m.position=[.2,.2,.2,.1,.1,.1];m.velocity=velocity or [.1,-.2,.3,-.4,.05,-.06]
 n.trajectory_reference('left',m)
 whole=JointState();whole.header=m.header
 for s in ('left','right'):
  whole.name.extend([f'{s}_joint{i}' for i in range(1,7)]+[f'{s}_gripper_joint1'])
  whole.position.extend([0.,.1,.1,0.,0.,0.,.025])
 n.reference(whole)
 return m

@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
def test_paired_reference_interpolates_received_velocity_and_hold_preserves_support(node,monkeypatch):
 n=node;monkeypatch.setattr(n,'count_publishers',lambda _:1)
 n.start_motors();vr(n,allowed=False,mode='HOLD');vr(n,allowed=True)
 m=sample(n);tick(n)
 assert n.sessions['left'].velocity_target==[0.]*6
 n.interpolators['left'].started-=1/30;tick(n)
 assert n.sessions['left'].target==pytest.approx(m.position)
 assert n.sessions['left'].ack_velocity==pytest.approx(m.velocity)
 assert [x.calls[-1][1][1] for x in n.readers['left'].motors[:6]]==pytest.approx(m.velocity)
 assert n.sessions['right'].ack_velocity==[0.]*6
 held=list(n.sessions['left'].target)
 vr(n,allowed=False);tick(n)
 assert n.sessions['left'].target==held
 assert n.sessions['left'].ack_velocity==[0.]*6
 assert_no_release(n)

@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
@pytest.mark.parametrize('bad',['expired','missing','nan','duplicate'])
def test_source_loss_stops_velocity_without_releasing_support(node,monkeypatch,bad):
 n=node;monkeypatch.setattr(n,'count_publishers',lambda _:1)
 n.start_motors();vr(n,allowed=False,mode='HOLD');vr(n,allowed=True)
 sample(n);tick(n);n.interpolators['left'].started-=1/30;tick(n)
 assert any(n.sessions['left'].ack_velocity)
 held=list(n.sessions['left'].target)
 if bad=='expired':
  q,v,t=n.trajectory_samples['left'];n.trajectory_samples['left']=(q,v,t-1)
 elif bad=='missing':n.trajectory_samples.clear()
 elif bad=='duplicate':monkeypatch.setattr(n,'count_publishers',lambda _:2)
 else:sample(n,[float('nan')]*6)
 tick(n)
 assert n.sessions['left'].target==held
 assert n.sessions['left'].ack_velocity==[0.]*6
 assert_no_release(n)

@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
def test_shutdown_zeroes_velocity_keeps_position_gains_and_torque(node,monkeypatch):
 n=node;monkeypatch.setattr(n,'count_publishers',lambda _:1)
 n.start_motors();vr(n,allowed=False,mode='HOLD');vr(n,allowed=True)
 sample(n);tick(n);n.interpolators['left'].started-=1/30;tick(n)
 old=n.readers['left'].motors[0].calls[-1][1]
 n.close();new=n.readers['left'].motors[0].calls[-1][1]
 assert new==(old[0],0.,*old[2:]);assert_no_release(n)

def test_relay_uses_reference_not_mock_feedback():
 from planning_execution import PhysicalExecution
 from control_msgs.msg import JointTrajectoryControllerState
 m=JointTrajectoryControllerState();m.joint_names=['left_joint1'];m.reference.positions=[.3];m.reference.velocities=[.12];m.feedback.velocities=[0.]
 output=[];n=NS(reference_pubs={'left':NS(publish=output.append)})
 PhysicalExecution.relay_reference(n,'left',m)
 assert list(output[0].velocity)==[.12] and list(output[0].position)==[.3] and output[0].header==m.header
