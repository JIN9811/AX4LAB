"""Exercise the actual action-proxy admission gate without submitting actions."""
import json
from pathlib import Path
import sys
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'))
import rclpy
from std_msgs.msg import String
from control_msgs.action import FollowJointTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from rclpy.action import GoalResponse
from planning_execution import PhysicalExecution
from rebot_vr_mock.side_identity import SIDE_SCHEMA

class ProxyTests(unittest.TestCase):
    def setUp(self):
        rclpy.init();self.node=PhysicalExecution()
        now=time.monotonic();self.node.output_time=self.node.actual_time=self.node.held_time=now
        self.node.output=dict(enabled=True,fault='',hold_requested=False,gravity_compensation=False,
            planning_support=True,side_schema=SIDE_SCHEMA,feedback_errors={})
        self.node.held=self.node.actual={f'{s}_joint{i}':0. for s in ('left','right') for i in range(1,7)}
    def tearDown(self):
        self.node.action_workers.shutdown(wait=True);self.node.destroy_node();rclpy.shutdown()
    def goal(self,frame=''):
        goal=FollowJointTrajectory.Goal();goal.trajectory.header.frame_id=frame
        goal.trajectory.joint_names=[f'left_joint{i}' for i in range(1,7)]
        goal.trajectory.points=[JointTrajectoryPoint(positions=[0.]*6)]
        return goal
    def test_normal_path_unchanged_then_recovery_blocks_external_goals(self):
        self.assertEqual(self.node.goal('left',self.goal()),GoalResponse.ACCEPT)
        self.node.reserved.clear();self.node.recovery_gate.claim('a')
        self.assertEqual(self.node.goal('left',self.goal()),GoalResponse.REJECT)
    def test_only_matching_verified_live_home_is_admitted(self):
        self.node.recovery_gate.claim('a')
        self.node.output['recovery']=dict(busy=True,attempt_id='a',homing_allowed=True)
        self.node.recovery_heartbeat(String(data=json.dumps(dict(attempt_id='a',busy=True,phase='HOMING',timestamp=time.time()))))
        self.assertEqual(self.node.goal('left',self.goal('motor-recovery:other')),GoalResponse.REJECT)
        self.assertEqual(self.node.goal('left',self.goal('motor-recovery:a')),GoalResponse.ACCEPT)
        self.assertFalse(self.node.ready())
        self.node.recovery_gate.alive-=3
        self.assertFalse(self.node.ready('motor-recovery:a'))
    def test_restarted_proxy_cannot_accept_owner_recovery_motion(self):
        self.node.output['recovery']=dict(busy=True,attempt_id='a',homing_allowed=True)
        self.assertEqual(self.node.goal('left',self.goal()),GoalResponse.REJECT)
    def test_delayed_homing_cannot_reopen_finalizing_gate(self):
        self.node.recovery_gate.claim('a')
        self.node.output['recovery']=dict(busy=True,attempt_id='a',homing_allowed=True)
        stamp=time.time()
        for phase,timestamp in [('FINALIZING',stamp),('HOMING',stamp-.1)]:
            self.node.recovery_heartbeat(String(data=json.dumps(dict(attempt_id='a',busy=True,phase=phase,timestamp=timestamp))))
        self.assertFalse(self.node.ready('motor-recovery:a'))

if __name__=='__main__':unittest.main()
