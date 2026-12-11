import unittest,threading,math
from types import SimpleNamespace as N
from rebot_vr_mock.gripper_coordinates import motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from planning_gripper_execution import GripperExecution
from control_msgs.action import FollowJointTrajectory as FJT
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration

class Tests(unittest.TestCase):
 def test_measured_arrival_and_existing_owner_service(self):
  raw=open_position('left')/2; names=['left_gripper_joint1','left_gripper_joint2'];positions=[motor_to_finger('left',raw)]*2
  goal=FJT.Goal();goal.trajectory.joint_names=names;goal.trajectory.points=[JointTrajectoryPoint(positions=positions,time_from_start=Duration(sec=1))]
  calls=[]
  def send(req):
   calls.append(req.parameters[0].value.double_value)
   return N(results=[N(successful=True)])
  handle=N(request=goal,is_cancel_requested=False,succeed=lambda:calls.append('success'),abort=lambda:calls.append('abort'))
  service=N(wait_for_service=lambda **kw:True,call_async=send)
  sampler=N(wait_for_server=lambda **kw:True,send_goal_async=lambda goal:N(accepted=True,get_result_async=lambda:N(status=4,result=N(error_code=0))))
  node=N(lock=threading.RLock(),replay_goals={},ready=lambda:True,actual=dict(zip(names,positions)),gripper_services={'left':service},gripper_samplers={'left':sampler},gripper_reserved={'left'},wait=lambda f,t:f,get_logger=lambda:N(error=lambda s:None))
  result=GripperExecution.execute_gripper(node,'left',handle)
  self.assertEqual(result.error_code,0);self.assertAlmostEqual(calls[0],raw);self.assertEqual(calls[1:],['success']);self.assertFalse(node.gripper_reserved)
 def test_unhealthy_owner_does_not_command(self):
  goal=FJT.Goal();goal.trajectory.joint_names=['left_gripper_joint1','left_gripper_joint2'];goal.trajectory.points=[JointTrajectoryPoint(positions=[0.,0.])]
  calls=[];handle=N(request=goal,is_cancel_requested=False,abort=lambda:calls.append('abort'))
  service=N(wait_for_service=lambda **kw:True,call_async=lambda req:calls.append('command'))
  node=N(lock=threading.RLock(),replay_goals={},ready=lambda:False,gripper_services={'left':service},gripper_reserved={'left'},get_logger=lambda:N(error=lambda s:None))
  result=GripperExecution.execute_gripper(node,'left',handle)
  self.assertEqual(calls,['abort']);self.assertNotEqual(result.error_code,0)
if __name__=='__main__':unittest.main()


# MTC includes the measured opening as its first point. An encoder position
# just beyond the command range is feedback, not a new out-of-range command.
import pytest
from rclpy.action import GoalResponse

def endpoint_node(side, start):
 names=[f'{side}_gripper_joint1',f'{side}_gripper_joint2']
 sent=[]
 service=N(wait_for_service=lambda **kw:True,call_async=lambda req:(sent.append(req.parameters[0].value.double_value) or N(results=[N(successful=True)])))
 sampler=N(wait_for_server=lambda **kw:True,send_goal_async=lambda goal:N(accepted=True,get_result_async=lambda:N(status=4,result=N(error_code=0))))
 node=N(lock=threading.RLock(),replay_goals={},claim_replay_goal=lambda *a:False,
  replay=N(busy=False),replay_validating=False,replay_pending_commands=set(),replay_pending_samplers=set(),
  scan_lease=N(token=None),ready=lambda:True,gripper_reserved=set(),active={'left':False,'right':False},reserved=set(),
  actual=dict.fromkeys(names,motor_to_finger(side,start)),gripper_services={side:service},gripper_samplers={side:sampler},
  wait=lambda f,t:f,get_logger=lambda:N(warning=lambda s:None,error=lambda s:None))
 return node,sent

def endpoint_goal(side, angles):
 goal=FJT.Goal();goal.trajectory.joint_names=[f'{side}_gripper_joint1',f'{side}_gripper_joint2']
 goal.trajectory.points=[JointTrajectoryPoint(positions=[motor_to_finger(side,a) if math.isfinite(a) else a]*2,time_from_start=Duration(sec=i)) for i,a in enumerate(angles)]
 return goal

@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('opening',[True,False])
def test_mtc_measured_start_outside_command_range_sends_only_valid_endpoint(side,opening):
 target=open_position(side) if opening else 0.
 start=target+(.039 if opening else -.02)
 node,sent=endpoint_node(side,start);goal=endpoint_goal(side,[start,(start+target)/2,target])
 sampled=[]
 send_goal=node.gripper_samplers[side].send_goal_async

 def record_goal(goal):
  stamp=goal.trajectory.points[-1].time_from_start
  assert 0 < stamp.sec+stamp.nanosec/1e9 <= .05
  sampled.extend(goal.trajectory.points[-1].positions)
  return send_goal(goal)

 node.gripper_samplers[side].send_goal_async=record_goal
 assert GripperExecution.gripper_goal(node,side,goal)==GoalResponse.ACCEPT
 assert sent==[]
 outcomes=[];handle=N(request=goal,is_cancel_requested=False,succeed=lambda:outcomes.append('success'),abort=lambda:outcomes.append('abort'))
 result=GripperExecution.execute_gripper(node,side,handle)
 assert result.error_code==0 and outcomes==['success']
 assert sent==pytest.approx([target])
 assert sampled==pytest.approx([motor_to_finger(side,target)]*2)
 assert node.actual[f'{side}_gripper_joint1']==motor_to_finger(side,start)

@pytest.mark.parametrize('angles',[[4.7,open_position('right')+.04],[.02,-.02],[float('nan'),0.]])
def test_mtc_still_rejects_invalid_command_endpoint_or_nonfinite_feedback(angles):
 node,sent=endpoint_node('right',4.7);goal=endpoint_goal('right',angles)
 assert GripperExecution.gripper_goal(node,'right',goal)==GoalResponse.REJECT
 assert not node.gripper_reserved and sent==[]

def test_mtc_still_rejects_uncoupled_fingers_at_start():
 node,sent=endpoint_node('right',4.7);goal=endpoint_goal('right',[4.7,0.])
 goal.trajectory.points[0].positions[1]=.02
 assert GripperExecution.gripper_goal(node,'right',goal)==GoalResponse.REJECT
 assert not node.gripper_reserved and sent==[]
