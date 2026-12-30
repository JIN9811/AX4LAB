"""Home via checked MoveIt trajectories; no torque, reset or CAN operations."""
import copy
import math
import time
import numpy as np
from moveit_msgs.msg import Constraints,JointConstraint,PlanningScene
from workcell_contacts import fixed_support_contacts
from retained_target import fresh_target
import moveit_motion as motion


class NoHomeSeparation(motion.PlanningFailure):
    """No trajectory has been executed and the original hold remains active."""


def home_request(side):
    request = motion.request(np.eye(4), side)
    goal = Constraints(name=side + '_home')
    for i in range(1, 7):
        goal.joint_constraints.append(JointConstraint(
            joint_name=f'{side}_joint{i}', position=0., tolerance_above=.0001,
            tolerance_below=0. if i in (2, 3) else .0001, weight=1.))
    request.goal_constraints = [goal]
    return request


def joint_request(side,targets):
    request=motion.request(np.eye(4),side)
    goal=Constraints(name=side+'_home_separation')
    for name,value in targets.items():
        goal.joint_constraints.append(JointConstraint(joint_name=name,position=float(value),
            tolerance_above=1e-8,tolerance_below=1e-8,weight=1.))
    request.goal_constraints=[goal]
    return request


def home_scene(node, strict_side=None, *, source=None):
    """Use the same fixed support contacts as the MTC GraspNet scene."""
    if source is None:
        source = node.route_scene()
    original = source.allowed_collision_matrix
    fixtures = {obj.id for obj in source.world.collision_objects if obj.header.frame_id == 'world'}
    matrix = fixed_support_contacts(original, fixtures, getattr(node,'model',None))
    if strict_side is not None:
        if matrix is original:
            matrix = copy.deepcopy(original)
        i=matrix.entry_names.index(strict_side+'_link2');j=matrix.entry_names.index(strict_side+'_link5')
        matrix.entry_values[i].enabled[j]=matrix.entry_values[j].enabled[i]=False
    if matrix is original:
        return None
    scene=PlanningScene(is_diff=True,allowed_collision_matrix=matrix)
    scene.robot_state.is_diff=True
    return scene


def plan(node,request,scene=None):
    if node.stop_event.is_set():raise RuntimeError('Canceled; home not started')
    node.state(True)
    goal=motion.move_goal(request,plan_only=True)
    if scene is not None:goal.planning_options.planning_scene_diff=scene
    return motion.plan_trajectory(node,goal)


def bounded_separation(trajectory,held,target):
    """OMPL may detour; constrain every output point, not only the goal."""
    joints=trajectory.joint_trajectory
    if set(joints.joint_names)!=set(target) or len(joints.joint_names)!=len(target) or not joints.points:return False
    for point in joints.points:
        if len(point.positions)!=len(joints.joint_names):return False
        for name,value in zip(joints.joint_names,point.positions):
            if not math.isfinite(value) or not min(held[name],target[name])-1e-5<=value<=max(held[name],target[name])+1e-5:return False
    return True


def execute_checked(node,trajectory,unchanged):
    if node.stop_event.is_set():raise RuntimeError('Canceled; home execution not started')
    _,actual=node.state(True)
    if any(k not in actual or not math.isfinite(actual[k]) or abs(actual[k]-v)>.02 for k,v in unchanged.items()):
        raise RuntimeError('Other arm moved during home planning; execution not started')
    if getattr(node,'recovery_attempt_id',None):
        trajectory=copy.deepcopy(trajectory)
        trajectory.joint_trajectory.header.frame_id='motor-recovery:'+node.recovery_attempt_id
    return motion.execute_trajectory(node,trajectory,unchanged)


def execute(node,request,unchanged,side):
    # No fallback after execution failure. Only a rejected, unexecuted plan can
    # enter recovery, and every candidate still passes HomeContactValidation.
    try:
        trajectory=plan(node,request,home_scene(node))
    except motion.PlanningFailure:
        scene=home_scene(node,side)
        try:
            trajectory=plan(node,request,scene)
        except motion.PlanningFailure:
            _,actual=node.state(True)
            snapshot=fresh_target(node,.1)
            if snapshot is None:
                raise RuntimeError('Home separation requires fresh retained targets')
            held=dict(snapshot[1]);names=[f'{side}_joint{i}' for i in range(1,7)]
            if any(n not in held or not math.isfinite(held[n]) or
                   abs(held[n]-actual[n])>math.radians(1) for n in names):
                raise RuntimeError('Home separation exceeds measured/HOLD one-degree bound')
            separation=None
            # Only joints between link2 and link5 affect this contact. Try the
            # observed direction, at most one degree; no invented escape pose.
            for index in (4,3,2):
                name=f'{side}_joint{index}'
                if abs(actual[name]-held[name])<1e-6:continue
                target={n:held[n] for n in names};target[name]=actual[name]
                try:candidate=plan(node,joint_request(side,target),home_scene(node))
                except motion.PlanningFailure:continue
                if not bounded_separation(candidate,held,target):continue
                separation=candidate
                break
            if separation is None:raise NoHomeSeparation('No collision-checked home separation; retained HOLD unchanged')
            node.state(True)
            node.log('HOME_SEPARATION',side=side,joint=name,target_rad=actual[name])
            execute_checked(node,separation,unchanged)
            getattr(node, "settle_handoff", node.settle)(unchanged)
            trajectory=plan(node,request,home_scene(node,side))
    execute_checked(node,trajectory,unchanged)
