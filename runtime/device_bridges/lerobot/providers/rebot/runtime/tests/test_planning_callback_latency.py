from types import SimpleNamespace as NS
import threading
from control_msgs.action import FollowJointTrajectory as FJT
from trajectory_msgs.msg import JointTrajectoryPoint
from rclpy.action import GoalResponse
from planning_execution import PhysicalExecution, ReplayCoordinator, ScanLease
from types import MethodType

def test_goal_callback_does_not_compile_splines_while_holding_feedback_lock(monkeypatch):
 import rebot_vr_mock.local_trajectory as module
 def forbidden(*_):raise AssertionError('Spline compilation blocks feedback callback')
 monkeypatch.setattr(module,'Trajectory',forbidden)
 names=[f'left_joint{i}' for i in range(1,7)]
 g=FJT.Goal();g.trajectory.joint_names=names
 a=JointTrajectoryPoint();a.positions=[.1]*6;a.velocities=[0.]*6
 b=JointTrajectoryPoint();b.positions=[.2]*6;b.velocities=[0.]*6;b.time_from_start.sec=2
 g.trajectory.points=[a,b]
 n=NS(lock=threading.RLock(),reserved=set(),ready=lambda frame:True,
  replay=ReplayCoordinator(),replay_validating=False,replay_pending_commands=set(),
  replay_pending_samplers=set(),recovery_frames={},scan_lease=ScanLease(),held=dict.fromkeys(names,.1),
  get_parameter=lambda _:NS(value=True),trajectory_rows=PhysicalExecution.trajectory_rows)
 n.claim_replay_goal=MethodType(PhysicalExecution.claim_replay_goal,n)
 assert PhysicalExecution.goal(n,'left',g)==GoalResponse.ACCEPT
