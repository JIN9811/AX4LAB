"""Held-object arm goals through the existing RViz/MoveGroup planning path."""
import copy
import numpy as np
from scipy.spatial.transform import Rotation
from moveit_msgs.msg import Constraints,JointConstraint
import moveit_motion
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.held_route_rebase import pose_target,compensated_pose
from rebot_vr_mock.planning_gripper import planning_gripper_target


class HeldPoseMotion:
    def move(self,stage):
        n=self.n;side=stage['side'];n.route_side(side)
        intent=stage['pose_intent'];critical=stage['name'] in ('receiver_approach','place_descend')
        approaching=stage['name'] in ('receiver_pre','receiver_approach')
        def check():
            status,joints=n.pick_check()
            if approaching:
                actual=status['raw'][side][6]
                target=planning_gripper_target(True,True,True,False,False,side=side)
                if not np.isfinite(actual) or abs(actual-target)>.08:
                    raise RuntimeError('Receiver gripper must remain fully open during approach')
            return status,joints
        status,_=check()
        if approaching:n.log('RECEIVER_OPEN_CONFIRMED',stage=stage['name'],side=side,motor_degrees=float(np.rad2deg(status['raw'][side][6])))
        for attempt in range(4 if critical else 1):
            check();state=self.scene_state();n.route_side(side)
            retained=dict(zip(state.joint_state.name,state.joint_state.position))
            _,measured=n.state(True);frames=fk(n.model,measured)
            if intent['kind']=='home':
                req=moveit_motion.request(np.eye(4),side)
                req.goal_constraints=[Constraints(joint_constraints=[JointConstraint(joint_name=k,position=float(v),tolerance_above=1e-5,tolerance_below=1e-5,weight=1.) for k,v in intent['joints'].items()])]
                target=None
            else:
                target=pose_target(intent,self.holder,self.relative,frames)
                commanded=target
                if attempt:
                    commanded=compensated_pose(target,fk(n.model,retained)[side+'_tcp'],frames[side+'_tcp'])
                req=moveit_motion.request(commanded,side)
                req.goal_constraints[0].position_constraints[0].constraint_region.primitives[0].dimensions=[.001]
                oc=req.goal_constraints[0].orientation_constraints[0]
                oc.absolute_x_axis_tolerance=oc.absolute_y_axis_tolerance=oc.absolute_z_axis_tolerance=.01
            # Preserve the owner's retained support target. No measured-position
            # reset, gain change or direct motor output occurs here.
            req.start_state=copy.deepcopy(state);req.start_state.is_diff=False
            goal=moveit_motion.move_goal(req,plan_only=True)
            for plan_attempt in range(3):
                check()
                try:
                    tr=moveit_motion.plan_trajectory(n,goal)
                    break
                except moveit_motion.InvalidMotionPlan:
                    if plan_attempt==2:raise
                    n.log('HELD_POSE_REPLAN',stage=stage['name'],attempt=plan_attempt+1,reason='Invalid generated path; same goal, unchanged collision checks')
            tr.joint_trajectory.header.frame_id='object-scan:'+n.route_lease_token
            n.log('HELD_POSE_PLAN',stage=stage['name'],attempt=attempt,goal=None if target is None else target.tolist(),points=len(tr.joint_trajectory.points))
            if approaching:n.pick_run_trajectory(tr,check=check)
            else:n.pick_run_trajectory(tr)
            self.expected=dict(retained);self.expected.update(zip(tr.joint_trajectory.joint_names,tr.joint_trajectory.points[-1].positions))
            if not critical:return
            _,measured=n.state(True);frames=fk(n.model,measured)
            target=pose_target(intent,self.holder,self.relative,frames);actual=frames[side+'_tcp']
            distance=float(np.linalg.norm(actual[:3,3]-target[:3,3]))
            angle=float(Rotation.from_matrix(actual[:3,:3]@target[:3,:3].T).magnitude())
            n.log('HELD_POSE_ENDPOINT',stage=stage['name'],attempt=attempt,error_m=distance,error_rad=angle)
            if distance<=.002 and angle<=.03:return
        raise RuntimeError('Measured '+stage['name']+' pose not reached after MoveIt replanning; grasp retained')
