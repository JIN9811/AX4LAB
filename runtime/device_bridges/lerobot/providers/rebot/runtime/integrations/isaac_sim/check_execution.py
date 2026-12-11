"""Live isolated verification, no fallback to hardware or workflow simulation."""
import json
import os
import time
from pathlib import Path
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from sensor_msgs.msg import JointState
from control_msgs.action import FollowJointTrajectory as FJT
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import Constraints,JointConstraint
from scene_setup import model_contract


def main():
    if os.environ.get('ROS_DOMAIN_ID')!='75':raise RuntimeError('Refusing non-Isaac domain')
    limits=model_contract()[1]
    rclpy.init();node=Node('isaac_execution_check')
    measured={}; samples=[]
    def state(m):
        measured.update(zip(m.name,m.position));samples.append(dict(measured))
    subscription=node.create_subscription(JointState,'/joint_states',state,10)
    def wait(future=None,condition=None,timeout=60):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            rclpy.spin_once(node,timeout_sec=.01)
            if future is not None and future.done():return future.result()
            if condition and condition():return
        raise TimeoutError('Isaac execution/feedback timeout')
    wait(condition=lambda:len(measured)==16,timeout=15)
    report={'backend':'isaac_physx','domain':75,'checks':[]}
    def perform(client,goal):
        if not client.wait_for_server(timeout_sec=15):raise RuntimeError('Action unavailable')
        handle=wait(client.send_goal_async(goal))
        if not handle.accepted:raise RuntimeError('Action rejected')
        result=wait(handle.get_result_async())
        if result.status!=4:raise RuntimeError(str(result))
        return result.result
    for side in ('left','right'):
        for kind in ('arm','gripper'):
            names=[n for n in measured if n.startswith(side+'_') and ('gripper' in n)==(kind=='gripper')]
            # PhysX can settle microradians beyond a joint stop; command legal
            # endpoints while retaining the independently measured error.
            start=[min(limits[n][1],max(limits[n][0],measured[n])) for n in names];target=list(start)
            if kind=='arm':target[0]+=.12
            else:target=[.025]*len(names)
            goal=FJT.Goal();goal.trajectory.joint_names=names
            goal.trajectory.points=[JointTrajectoryPoint(positions=start,time_from_start=Duration()),
                                    JointTrajectoryPoint(positions=target,time_from_start=Duration(sec=2))]
            result=perform(ActionClient(node,FJT,f'/{side}_{kind}_controller/follow_joint_trajectory'),goal)
            error=max(abs(measured[n]-x) for n,x in zip(names,target))
            assert result.error_code==0 and error<(.002 if kind=='gripper' else .02),(result,error)
            report['checks'].append({'path':'FollowJointTrajectory','side':side,'group':kind,'max_error':error})
    client=ActionClient(node,MoveGroup,'/move_action')
    for side in ('left','right'):
        goal=MoveGroup.Goal();goal.request.group_name=side+'_arm'
        goal.request.allowed_planning_time=5.;goal.request.num_planning_attempts=3
        goal.request.max_velocity_scaling_factor=.3;goal.request.max_acceleration_scaling_factor=.3
        goal.request.start_state.is_diff=True;goal.planning_options.plan_only=False
        names=[side+'_joint'+str(i) for i in range(1,7)]
        target={n:measured[n] for n in names};target[names[0]]-=.08
        goal.request.goal_constraints=[Constraints(joint_constraints=[JointConstraint(joint_name=n,position=x,tolerance_above=.001,tolerance_below=.001,weight=1.) for n,x in target.items()])]
        result=perform(client,goal)
        assert result.error_code.val==1,result.error_code
        error=max(abs(measured[n]-x) for n,x in target.items())
        assert error<.02,error
        report['checks'].append({'path':'MoveIt Plan & Execute','side':side,'max_error':error})
    report['sample_count']=len(samples)
    Path('/sim/execution-check.json').write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
    node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
