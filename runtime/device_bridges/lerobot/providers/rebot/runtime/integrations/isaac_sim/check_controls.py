"""Verify live cancellation, pause failures and rejected goals in domain 75."""
import json
import os
from pathlib import Path
import time
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from sensor_msgs.msg import JointState
from control_msgs.action import FollowJointTrajectory as FJT
from std_srvs.srv import SetBool
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from scene_setup import model_contract

def main():
    if os.environ.get('ROS_DOMAIN_ID')!='75':raise RuntimeError('Simulation only')
    rclpy.init();n=Node('isaac_control_check');measured={};limits=model_contract()[1]
    n.create_subscription(JointState,'/joint_states',lambda m:measured.update(zip(m.name,m.position)),10)
    def wait(future=None,condition=None,timeout=15):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            rclpy.spin_once(n,timeout_sec=.01)
            if future is not None and future.done():return future.result()
            if condition and condition():return
        raise TimeoutError('Isaac control response unavailable')
    wait(condition=lambda:len(measured)==16)
    client=ActionClient(n,FJT,'/left_arm_controller/follow_joint_trajectory');assert client.wait_for_server(timeout_sec=10)
    pause=n.create_client(SetBool,'/isaac/play');assert pause.wait_for_service(timeout_sec=10)
    def playing(value):assert wait(pause.call_async(SetBool.Request(data=value))).success
    def goal():
        g=FJT.Goal();g.trajectory.joint_names=['left_joint'+str(i) for i in range(1,7)]
        q=[min(limits[k][1],max(limits[k][0],measured[k])) for k in g.trajectory.joint_names]
        end=list(q);end[0]+=.08
        g.trajectory.points=[JointTrajectoryPoint(positions=q),JointTrajectoryPoint(positions=end,time_from_start=Duration(sec=10))]
        return g
    checks=[]
    try:
        bad=goal();bad.trajectory.points[-1].positions[0]=99.
        assert not wait(client.send_goal_async(bad)).accepted;checks.append('out_of_range_rejected')
        bad=goal();bad.goal_time_tolerance.sec=-1
        assert not wait(client.send_goal_async(bad)).accepted;checks.append('negative_timeout_rejected')
        h=wait(client.send_goal_async(goal()));assert h.accepted
        assert not wait(client.send_goal_async(goal())).accepted;checks.append('overlap_rejected')
        assert wait(h.cancel_goal_async()).goals_canceling
        result=wait(h.get_result_async());assert result.status==5,result
        checks.append('running_cancel_canceled')
        h=wait(client.send_goal_async(goal()));assert h.accepted
        playing(False)
        assert wait(h.cancel_goal_async()).goals_canceling
        result=wait(h.get_result_async());assert result.status==5,result
        checks.append('paused_cancel_canceled');playing(True)
        time0=time.monotonic();wait(condition=lambda:time.monotonic()-time0>.2)
        h=wait(client.send_goal_async(goal()));assert h.accepted
        playing(False);result=wait(h.get_result_async());assert result.status==6,result
        assert result.result.error_code==FJT.Result.PATH_TOLERANCE_VIOLATED
        checks.append('pause_aborted_not_success')
        assert not wait(client.send_goal_async(goal())).accepted;checks.append('paused_goal_rejected')
    finally:playing(True)
    Path('/sim/control-check.json').write_text(json.dumps({'checks':checks},indent=2));print(checks)
    n.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
