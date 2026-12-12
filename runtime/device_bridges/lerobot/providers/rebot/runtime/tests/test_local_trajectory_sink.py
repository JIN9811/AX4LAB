import json,time
import pytest
from types import SimpleNamespace as NS
from test_no_bulk_release import node,tick,assert_no_release
from test_release_hold import vr
from test_local_trajectory import path
from rebot_vr_mock.side_identity import SIDE_SCHEMA
OPTIONS=dict(local_trajectory=True,preserve_planning_support=True,manual_enable=True)
def load(n,id='test'):
 p=path();p[0]['q']=list(n.sessions['left'].target)
 n.local_command(NS(data=json.dumps(dict(op='load',id=id,side='left',stamp=n.get_clock().now().nanoseconds/1e9,
  names=[f'left_joint{i}' for i in range(1,7)],points=p))))
 if 'left' in n.local_pending:
  n.local_pending['left'][1].result(timeout=1);n.accept_local()
def authorize(n,id='test'):
 n.vr_status(NS(data=json.dumps(dict(backend='mock',side_schema=SIDE_SCHEMA,mode='TELEOP',allowed={'left':True,'right':False},trajectory_ids={'left':id}))))
@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
def test_local_samples_at_motor_tick_without_joint_state_or_velocity_relay(node):
 n=node;n.start_motors();vr(n,allowed=False,mode='HOLD');load(n);authorize(n)
 tick(n);assert n.local_buffers['left'].state=='running'
 assert n.sessions['left'].ack_velocity==[0.]*6
 n.local_buffers['left'].started-=.5;tick(n)
 b=n.local_buffers['left'];q,v=b.trajectory.sample(b.elapsed)
 assert n.sessions['left'].ack_target==pytest.approx(q)
 assert n.sessions['left'].ack_velocity==pytest.approx(v)
 assert any(abs(x)>.01 for x in v)
 for j,m in enumerate(n.readers['left'].motors[:6]):
  assert m.calls[-1][1][:2]==pytest.approx((q[j],v[j]))
 assert_no_release(n)
@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
@pytest.mark.parametrize('reason',['hold','cancel','heartbeat','id'])
def test_interruption_is_terminal_and_preserves_position_and_torque(node,reason):
 n=node;n.start_motors();vr(n,allowed=False,mode='HOLD');load(n);authorize(n);tick(n)
 n.local_buffers['left'].started-=.5;tick(n);held=list(n.sessions['left'].target)
 if reason=='hold':n.hold(None,NS())
 elif reason=='cancel':n.local_command(NS(data=json.dumps(dict(op='cancel',id='test',side='left'))))
 elif reason=='heartbeat':n.lease.status_time-=1.
 else:authorize(n,'wrong')
 tick(n);authorize(n);tick(n)
 assert n.local_buffers['left'].state=='canceled'
 assert n.sessions['left'].target==held and n.sessions['left'].ack_velocity==[0.]*6
 assert_no_release(n)
@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
def test_duplicate_load_does_not_reset_clock_or_revive_canceled_id(node):
 n=node;n.start_motors();vr(n,allowed=False,mode='HOLD');load(n);authorize(n);tick(n)
 first=n.local_buffers['left'];load(n);assert n.local_buffers['left'] is first
 first.cancel();load(n);assert n.local_buffers['left'] is first and first.state=='canceled'

@pytest.mark.parametrize('node',[OPTIONS],indirect=True)
def test_local_action_reaches_fake_can_without_virtual_jtc(node):
 import threading,subprocess,sys,os
 from pathlib import Path
 import rclpy
 from rclpy.action import ActionClient
 from rclpy.executors import SingleThreadedExecutor,MultiThreadedExecutor
 from rclpy.parameter import Parameter
 from control_msgs.action import FollowJointTrajectory as FJT
 from trajectory_msgs.msg import JointTrajectoryPoint
 from planning_execution import PhysicalExecution
 n=node;n.start_motors()
 # Fake encoder follows the actual final send_mit arguments, not a topic echo.
 for side,r in n.readers.items():
  def read(r=r):
   q=r.q.copy()
   for i,m in enumerate(r.motors[:6]):
    sent=[event[1] for event in m.calls if event[0]=='mit']
    if sent:q[i]=sent[-1][0]
   return q
  r.read=read
 child=subprocess.Popen([sys.executable,str(Path(__file__).parents[1]/'tools/planning_execution.py'),'--ros-args','-p','local_trajectory:=true'],env=os.environ.copy())
 p=rclpy.create_node('local_action_test_client')
 owner=SingleThreadedExecutor();owner.add_node(n);owner.add_node(p)
 threads=[threading.Thread(target=owner.spin,daemon=True)]
 for t in threads:t.start()
 c=ActionClient(p,FJT,'/physical_left_arm_controller/follow_joint_trajectory')
 def wait(f):
  end=time.monotonic()+5
  while not f.done() and time.monotonic()<end:time.sleep(.01)
  assert f.done();return f.result()
 try:
  assert c.wait_for_server(timeout_sec=2)
  end=time.monotonic()+3
  while not n.lease.ready_to_enable and time.monotonic()<end:time.sleep(.01)
  assert n.lease.ready_to_enable and not n.fault
  g=FJT.Goal();g.trajectory.joint_names=[f'left_joint{i}' for i in range(1,7)]
  a=JointTrajectoryPoint();a.positions=list(n.sessions['left'].target);a.velocities=[0.]*6
  b=JointTrajectoryPoint();b.positions=list(a.positions);b.positions[0]+=.02;b.positions[2]=.01;b.velocities=[0.]*6;b.time_from_start.nanosec=400000000
  g.trajectory.points=[a,b]
  h=wait(c.send_goal_async(g));assert h.accepted
  result=wait(h.get_result_async()).result
  assert result.error_code==0,result.error_string
  assert any(abs(event[1][1])>.001 for event in n.readers['left'].motors[0].calls if event[0]=='mit')
  assert n.sessions['left'].target==pytest.approx(b.positions)
  assert_no_release(n)
 finally:
  child.terminate();child.wait(timeout=3)
  owner.shutdown(timeout_sec=2)
  for t in threads:t.join(timeout=2)
  c.destroy();p.destroy_node()
