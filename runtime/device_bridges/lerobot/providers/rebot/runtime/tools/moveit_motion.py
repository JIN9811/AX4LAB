"""Shared automatic-motion front end to RViz's MoveIt execution manager.

Pose goals use MoveGroup; checked Cartesian/full-route segments use
ExecuteTrajectory. Neither path writes CAN, torque, gains or joint targets.
"""
from contextlib import nullcontext
from pathlib import Path
import time

from scipy.spatial.transform import Rotation
import yaml
from geometry_msgs.msg import Pose, Vector3
from moveit_msgs.msg import MotionPlanRequest, Constraints, PositionConstraint, OrientationConstraint
from moveit_msgs.action import MoveGroup, ExecuteTrajectory
from shape_msgs.msg import SolidPrimitive

RVIZ_PLANNING_CONFIG = Path(__file__).resolve().parents[1] / 'config/grasp-search.rviz'
DEFAULT_PLANNING_SCALING = (.15, .15)


def _validated_scaling(scaling):
    velocity, acceleration = scaling
    if not all(type(value) in (int, float) and 0 < value <= 1 for value in (velocity, acceleration)):
        raise ValueError('Velocity and acceleration scaling must be in (0, 1]')
    return float(velocity), float(acceleration)


def rviz_planning_scaling(config=RVIZ_PLANNING_CONFIG):
    """Read the velocity and acceleration pair saved by RViz MotionPlanning."""
    try:
        settings = yaml.safe_load(Path(config).read_text())
        motion_planning, = (
            display for display in settings['Visualization Manager']['Displays']
            if display.get('Class') == 'moveit_rviz_plugin/MotionPlanning'
        )
        return _validated_scaling(
            (motion_planning['Velocity_Scaling_Factor'], motion_planning['Acceleration_Scaling_Factor'])
        )
    except (OSError, AttributeError, KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        raise RuntimeError(f'Cannot read the RViz MotionPlanning scaling from {config}: {exc}') from exc


class PlanningFailure(RuntimeError):
    """MoveIt returned a failed plan (distinct from transport/cancellation)."""
    pass

class InvalidMotionPlan(PlanningFailure):
    """The computed path failed MoveIt's response validation; never execute it."""
    pass

def pose(t):
    p=Pose();p.position.x,p.position.y,p.position.z=map(float,t[:3,3])
    p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w=map(float,Rotation.from_matrix(t[:3,:3]).as_quat())
    return p

def request(t,side="left",joints=None,*,scaling=DEFAULT_PLANNING_SCALING):
    if side not in ("left","right"):raise ValueError("Unknown arm")
    r=MotionPlanRequest();r.group_name=side+'_arm';r.pipeline_id='ompl';r.planner_id='RRTConnect'
    r.allowed_planning_time=4.;r.num_planning_attempts=2;r.start_state.is_diff=True
    r.max_velocity_scaling_factor, r.max_acceleration_scaling_factor = _validated_scaling(scaling)
    r.workspace_parameters.header.frame_id='world';r.workspace_parameters.min_corner=Vector3(x=-1.,y=-1.,z=-.1);r.workspace_parameters.max_corner=Vector3(x=2.,y=1.,z=2.)
    if joints is not None:
        r.start_state.joint_state.name=list(joints)
        r.start_state.joint_state.position=list(joints.values())
    p=pose(t);c=Constraints(name=side+'_camera_observation')
    pc=PositionConstraint();pc.header.frame_id='world';pc.link_name=side+'_tcp';pc.weight=1.
    pc.constraint_region.primitives=[SolidPrimitive(type=SolidPrimitive.SPHERE,dimensions=[.005])];pc.constraint_region.primitive_poses=[p]
    oc=OrientationConstraint();oc.header.frame_id='world';oc.link_name=side+'_tcp';oc.orientation=p.orientation;oc.weight=1.
    oc.absolute_x_axis_tolerance=oc.absolute_y_axis_tolerance=oc.absolute_z_axis_tolerance=.05
    c.position_constraints=[pc];c.orientation_constraints=[oc];r.goal_constraints=[c];return r


def move_goal(plan_request,plan_only=False):
    goal=MoveGroup.Goal();goal.request=plan_request
    goal.planning_options.plan_only=plan_only
    goal.planning_options.replan=False;goal.planning_options.look_around=False
    return goal

def cancel_late(node,pending):
    """Retain unresolved ownership; never release torque on an action timeout."""
    if hasattr(node,'recover_late_acceptance'):
        node.recover_late_acceptance(pending)
        return
    def cancel(future):
        try:
            handle=future.result()
            if handle and handle.accepted:handle.cancel_goal_async()
        except Exception as exc:node.log('MOTION_CANCEL_UNCONFIRMED',message=str(exc))
    pending.add_done_callback(cancel)


def cancel_active_goal(node):
    """Send at most one cancellation per accepted action, including concurrent Stop."""
    with getattr(node,'lock',nullcontext()):
        goal=node.goal
        if goal is None or getattr(node,'_cancelled_goal',None) is goal:
            return
        try:
            goal.cancel_goal_async()
            node._cancelled_goal=goal
        except Exception as exc:
            node.log('MOTION_CANCEL_UNCONFIRMED',message=str(exc))


def run_action(node,client,goal,unchanged,*,check=None,description='Motion',
               event='MOVE_RESULT',server_timeout=2.):
    """One acceptance, cancellation, terminal-result and physical-idle contract."""
    if node.stop_event.is_set():raise RuntimeError('Canceled')
    if not client.wait_for_server(timeout_sec=server_timeout):raise RuntimeError(description+' action unavailable')
    with getattr(node,'lock',nullcontext()):
        if node.stop_event.is_set():raise RuntimeError('Canceled')
        node._cancelled_goal=None
        node._hold_future=None
        node.moving=True
        pending=client.send_goal_async(goal)
    try:node.goal=node.await_future(pending,10,ignore_stop=True)
    except Exception:
        cancel_late(node,pending)
        raise
    if not node.goal.accepted:
        node.moving=False;node.goal=None
        raise RuntimeError(description+' rejected')
    future=None
    try:
        future=node.goal.get_result_async();deadline=time.monotonic()+90
        while not future.done():
            if node.stop_event.is_set():raise RuntimeError('Canceled')
            if check is not None:check()
            else:
                state,joints=getattr(node,'motion_state',node.state)()
                changed={k:dict(initial=v,current=joints[k],delta=joints[k]-v)
                         for k,v in unchanged.items() if abs(joints[k]-v)>.02}
                if state.get('fault') or changed:
                    node.log('MOTION_GUARD',description=description,fault=state.get('fault',''),
                             changed=changed,measured_timestamp=state.get('timestamp'))
                    raise RuntimeError('Fault or other-arm movement during '+description)
            if time.monotonic()>deadline:raise RuntimeError(description+' execution timeout')
            getattr(node,'motion_poll',time.sleep)(.03)
        result=future.result()
        # A terminal MoveIt result does not alone prove the motor owner is idle.
        node.confirm_stopped(unchanged)
        node.moving=False;node.goal=None
        node.log(event,status=result.status,code=result.result.error_code.val,moveit_code=result.result.error_code.val)
        if result.status!=4 or result.result.error_code.val!=1:
            raise RuntimeError('Physical '+description+' failed; code '+str(result.result.error_code.val)+'; retained target')
        return result
    except Exception:
        if node.goal is not None and (future is None or not future.done()):
            cancel_active_goal(node)
        # Keep moving/goal until idle is known. Outer recovery owns uncertainty.
        raise


def execute_trajectory(node,trajectory,unchanged,*,check=None):
    goal=ExecuteTrajectory.Goal(trajectory=trajectory)
    return run_action(node,node.pick_execute,goal,unchanged,check=check,
                      description='pick segment',event='PICK_EXECUTION')


def plan_trajectory(node,goal):
    """Plan-only MoveGroup request; preserve the caller's complete scene diff."""
    if not goal.planning_options.plan_only:raise ValueError('Plan-only request required')
    if node.stop_event.is_set():raise RuntimeError('Canceled')
    if not node.move.wait_for_server(timeout_sec=2.):raise RuntimeError('MoveGroup unavailable')
    pending=node.move.send_goal_async(goal)
    try:handle=node.await_future(pending,5)
    except Exception:
        cancel_late(node,pending)
        raise
    if not handle.accepted:raise RuntimeError('Place planning rejected')
    try:result=node.await_future(handle.get_result_async(),15)
    except BaseException:handle.cancel_goal_async();raise
    if result.status==5 or result.result.error_code.val==-7:raise RuntimeError('Planning canceled or preempted')
    if result.result.error_code.val==-2:raise InvalidMotionPlan('Computed path failed collision/response validation')
    if result.status!=4 or result.result.error_code.val!=1:raise PlanningFailure('Planning request failed; MoveIt code '+str(result.result.error_code.val))
    return result.result.planned_trajectory


def confirm_stopped(self,right):
    # A scene refresh cannot establish or invalidate motor idle.
    feedback=getattr(self,'motor_feedback',None) or getattr(self,'motion_state',self.state)
    result_received=time.time()
    deadline=time.monotonic()+1.
    while time.monotonic()<deadline:
        if self.stop_event.is_set():raise RuntimeError('Explicit Stop requested')
        state,q=feedback()
        if state.get('fault') or state.get('hold_requested') or not state.get('enabled') or not state.get('gravity_ready'):
            raise RuntimeError('Owner not healthy after action result')
        if any(abs(q[k]-v)>.02 for k,v in right.items()):raise RuntimeError('Other arm changed')
        tracking=state.get('tracking',{})
        if state.get('timestamp',0)>result_received and all(side in tracking and tracking[side] is False for side in ('left','right')):return
        getattr(self,'motion_poll',time.sleep)(.03)
    raise RuntimeError('Controller idle state unconfirmed')
