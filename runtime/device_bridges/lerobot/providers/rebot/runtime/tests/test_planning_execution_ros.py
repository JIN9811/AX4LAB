"""Isolated ROS test; no CAN, motor owner, or physical namespace is used."""
import importlib.util,json,math,os,threading,time
from pathlib import Path
import pytest
rclpy=pytest.importorskip('rclpy')
from rclpy.node import Node
from rclpy.action import ActionServer,ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from control_msgs.action import FollowJointTrajectory as FJT
from trajectory_msgs.msg import JointTrajectoryPoint
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from rebot_vr_mock.side_identity import SIDE_SCHEMA

@pytest.mark.skipif(os.environ.get('ROS_DOMAIN_ID')!='89',reason='Only isolated domain 89')
def test_proxy_uses_actual_feedback_and_rejects_stale_start():
 spec=importlib.util.spec_from_file_location('planning_proxy',Path(__file__).parents[1]/'tools/planning_execution.py')
 mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
 rclpy.init();stub=Node('fake_physical_test');group=ReentrantCallbackGroup()
 names=[f'left_joint{i}' for i in range(1,7)];state={'held':[.1]*6,'actual':[.04]*6,'sampled':[.7]*6,'offset':0.}
 pubs={key:stub.create_publisher(JointState,topic,10) for key,topic in [('held','/hardware/accepted_targets'),('actual','/hardware/joint_states'),('sampled','/joint_states')]}
 status=stub.create_publisher(String,'/hardware/output_status',10)
 def publish():
  for key,pub in pubs.items():
   msg=JointState();msg.header.stamp=stub.get_clock().now().to_msg();msg.name=names;msg.position=list(state[key]);pub.publish(msg)
  status.publish(String(data=json.dumps(dict(enabled=True,fault='',hold_requested=False,feedback_errors={},planning_support=True,side_schema=SIDE_SCHEMA))))
 stub.create_timer(.01,publish,callback_group=group)
 def run(h):
  points=h.request.trajectory.points
  state['sampled']=list(points[-1].positions)
  if points[0].positions!=points[-1].positions:
   state['held']=list(points[-1].positions)
   state['actual']=[x-state['offset'] for x in state['held']]
  h.succeed();result=FJT.Result();result.error_code=0;return result
 sampler=ActionServer(stub,FJT,'/left_arm_controller/follow_joint_trajectory',execute_callback=run,callback_group=group)
 proxy=mod.PhysicalExecution();proxy.settle_timeout=.2
 executor=MultiThreadedExecutor(num_threads=8);executor.add_node(stub);executor.add_node(proxy)
 thread=threading.Thread(target=executor.spin,daemon=True);thread.start()
 client=ActionClient(stub,FJT,'/physical_left_arm_controller/follow_joint_trajectory',callback_group=group)
 def wait(f):
  end=time.monotonic()+4
  while not f.done() and time.monotonic()<end:time.sleep(.01)
  assert f.done();return f.result()
 def send(first,last):
  g=FJT.Goal();g.trajectory.joint_names=names
  a=JointTrajectoryPoint();a.positions=[first]*6
  b=JointTrajectoryPoint();b.positions=[last]*6;b.time_from_start.nanosec=100000000
  g.trajectory.points=[a,b];return wait(client.send_goal_async(g))
 try:
  assert client.wait_for_server(timeout_sec=2)
  end=time.monotonic()+2
  while not proxy.ready() and time.monotonic()<end:time.sleep(.01)
  assert not send(.04,.2).accepted # measured sag is not the retained command
  h=send(.1,.2);assert h.accepted
  assert wait(h.get_result_async()).result.error_code==0
  state['offset']=math.radians(3.141) # Observed scale-carry offset fits the requested five-degree tolerance.
  h=send(.2,.3);assert h.accepted
  assert wait(h.get_result_async()).result.error_code==0
  state['offset']=math.radians(5.01)
  h=send(.3,.4);assert h.accepted
  result=wait(h.get_result_async()).result
  assert result.error_code==FJT.Result.GOAL_TOLERANCE_VIOLATED
  assert 'Endpoint not reached' in result.error_string
  assert state['held']==[.4]*6
  assert not proxy.active['left']
 finally:
  executor.shutdown(timeout_sec=2);thread.join(timeout=2);client.destroy();sampler.destroy();proxy.destroy_node();stub.destroy_node();rclpy.shutdown()
