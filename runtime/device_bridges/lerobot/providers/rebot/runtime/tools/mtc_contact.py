"""Execute an authored contact task alone or during inference on a frozen D405 frame."""
from contextlib import ExitStack
from retained_target import fresh_target
import json
import time

from moveit_msgs.msg import RobotState
from moveit_msgs.srv import GetStateValidity
from rcl_interfaces.msg import Parameter,ParameterType,ParameterValue
from rcl_interfaces.srv import SetParameters

from contact_geometry import (bed_plane, body_edge, contact_frame, housing_clear, plan_grid,
                              raised_bed_features, within_bed_contact)
import numpy as np
from force_control import ContactLoop, direct_retreat
from mtc_transfer import set_phase
from moveit_motion import request, move_goal, plan_trajectory, rviz_planning_scaling
from rebot_vr_mock.gripper_coordinates import finger_to_motor, motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.planning_execution import validate_start
from printer_contact_frame import contact_body
from printer_wrist_bed import ROOT, _printer


def _camera_link(node, p, start, target, scaling, *, return_joints=None):
    """Use MoveIt's direct Cartesian service, independent of the grasp solver."""
    state = RobotState(is_diff=True)
    state.joint_state.name, state.joint_state.position = list(start), list(start.values())
    began = time.monotonic()
    try:
        path = node.pick_cartesian(state, target, scaling=scaling, max_step=.003)
        tr = path.joint_trajectory
        validate_start(tr.joint_names, tr.points[0].positions, start)
        if return_joints is not None:
            # Preserve the captured command exactly across the handoff. The
            # solver may converge a fraction of a milliradian from its seed.
            validate_start(tr.joint_names, tr.points[-1].positions, return_joints, tolerance=.001)
            tr.points[-1].positions = [float(return_joints[k]) for k in tr.joint_names]
    except (RuntimeError, ValueError) as exc:
        if node.stop_event.is_set():
            raise
        node.log('CONTACT_CARTESIAN_FALLBACK', arm=p['arm'], reason=str(exc))
        return None
    node.log('CONTACT_CARTESIAN', arm=p['arm'], returning=return_joints is not None,
             seconds=time.monotonic()-began, points=len(tr.points))
    return path


def plan(node, p, joints, layout, *, paired=False, capture=None, home_pending=None, preparing=False):
    side = p['arm']
    printer = _printer(layout,p['frame']) if layout is not None else None
    if printer:
        measured = contact_body(ROOT, layout, p['frame'], side, capture=capture, standalone=preparing or not paired)
        if measured is not None:
            printer = measured, printer[1]
            node.log('CONTACT_PRINTER_FRAME', printer=p['frame'], arm=side,
                     source='registered_wrist' if preparing or not paired else 'current_wrist', body=measured.tolist())
    hover,tip,normal,tangent = contact_frame(node.model,joints,p,printer)
    if p.get('contact_surface') == 'body_edge':
        local = np.linalg.solve(printer[0], hover)
        edge = body_edge() @ local[:3,:3].T + local[:3,3]
        if not housing_clear(local,edge,*raised_bed_features(),plane=bed_plane(printer,p)):
            raise ValueError('Gripper motor overlaps the plate tab. Move the edge toward the door.')
    approach = None
    if printer:
        velocity, acceleration = rviz_planning_scaling()
        scaling = (p.get('velocity', velocity), acceleration)
        if paired and direct_retreat(p):
            approach = _camera_link(node, p, joints, hover, scaling)
    if printer and approach is None:
        if preparing:
            raise RuntimeError('No direct contact approach')
        if home_pending is not None:
            home_pending.result()
        req = request(hover,side,joints,scaling=scaling)
        goal = req.goal_constraints[0]
        # The random OMPL goal radius must stay inside the nominal tip clearance.
        goal.position_constraints[0].constraint_region.primitives[0].dimensions = [.000025]
        oc = goal.orientation_constraints[0]
        oc.absolute_x_axis_tolerance = oc.absolute_y_axis_tolerance = oc.absolute_z_axis_tolerance = (
            .00015 if p.get('displacement_mm') else .002)
        approach = plan_trajectory(node,move_goal(req,plan_only=True))
    if approach is not None:
        traj = approach.joint_trajectory
        joints = dict(joints,**dict(zip(traj.joint_names,traj.points[-1].positions)))
    def check(values, *, optional=False):
        if node.stop_event.is_set():
            raise RuntimeError('Contact planning canceled')
        q = dict(joints,**values)
        state = RobotState(is_diff=True)
        state.joint_state.name, state.joint_state.position = list(q),list(q.values())
        result = node.pick_service(node.place_validity,GetStateValidity.Request(robot_state=state))
        if not result.valid and not within_bed_contact(node.model, q, p, printer, result.contacts):
            if optional:
                return False
            raise RuntimeError('Contact sweep is obstructed: '+', '.join(
                c.contact_body_1+' / '+c.contact_body_2 for c in result.contacts[:2]))
    body_probe = p.get('contact_surface') == 'body_edge' and 'stroke_mm' not in p
    depth_rows = [] if printer and (p.get('level_sweep') or p.get('displacement_mm') or body_probe) else None
    jaw_rows = [] if depth_rows is not None and (p.get('tracking_mm') or body_probe) else None
    leveling = {} if jaw_rows is not None and p.get('contact_surface') == 'body_edge' else None
    grid,projection = plan_grid(node.model,joints,p,tip,normal,tangent,check,
                                depth_rows=depth_rows,jaw_rows=jaw_rows,leveling=leveling,printer=printer)
    payload = dict(grid=grid,projection=projection,depth_rows=depth_rows,jaw_rows=jaw_rows,
                   leveling=leveling)
    ContactLoop(p, **payload)
    return approach, payload


def gripper(node,target):
    side = node.side
    sent = time.time()
    arg = Parameter(name='motor_radians',value=ParameterValue(
        type=ParameterType.PARAMETER_DOUBLE,double_value=float(target)))
    result = node.pick_service(node.route_gripper_positions[side],SetParameters.Request(parameters=[arg])).results[0]
    if not result.successful:
        raise RuntimeError(result.reason)
    deadline = time.monotonic()+4
    while time.monotonic()<deadline:
        state,_ = node.pick_check()
        if state['timestamp'] > sent and abs(state['raw'][side][6]-target)<.075:
            node.sync_pick_gripper()
            return
        time.sleep(.03)
    raise RuntimeError('Gripper did not reach contact width')


def control(node, kind, p, payload):
    def call(op, **fields):
        data = json.dumps(dict(op=op,token=node.route_lease_token,**fields),allow_nan=False)
        arg = Parameter(name='request',value=ParameterValue(type=ParameterType.PARAMETER_STRING,string_value=data))
        [result] = node.pick_service(node.force_motion,SetParameters.Request(parameters=[arg])).results
        if not result.successful:
            raise RuntimeError(result.reason)
        return json.loads(result.reason)
    status = call('start',kind=kind,params=p,**payload)
    try:
        while status['phase'] not in ('done','failed'):
            node.pick_check()
            time.sleep(.05)
            status = call('poll',id=status['id'])
            node.mtc_transfer['force'] = status
        node.log('CONTACT_RESULT',result=status)
        if status.get('interrupted'):
            raise RuntimeError(status['reason'])
        return status
    except Exception:
        call('cancel',id=status['id'])
        raise


def plan_retreat(node, p, joints, payload, paired, layout, *, preparing=False):
    """Plan from the lifted outer edge while the arm is still at departure."""
    from graspnet_mtc_pick import plan_segments
    from printer_wrist_bed import ROOT, _PrinterPlanningView
    side = p['arm']
    names = [f'{side}_joint{i}' for i in range(1, 7)]
    target = {k:float(joints[k]) if paired else 0. for k in names}
    start = dict(joints)
    start.update(zip(names, map(float, payload['grid'][-1][0])))
    velocity, acceleration = rviz_planning_scaling()
    if paired:
        camera = fk(node.model, joints)[side+'_tcp']
        path = _camera_link(node, p, start, camera, (p.get('velocity',velocity),acceleration),
                            return_joints=joints)
        if path is not None:
            return path
        if preparing:
            raise RuntimeError('No direct contact return')
    # The hardware MoveGroup adapter always uses the live HOLD. Use the MTC
    # FixedState on a private scene so the sweep exit can be planned ahead.
    view = _PrinterPlanningView(node, ROOT, p['frame'], layout)
    _, (result,) = plan_segments(view, 'joint_move', measured_start=start, joint_target=target,
                                joint_velocity_scale=p.get('velocity', velocity),
                                joint_acceleration_scale=acceleration, publish_path=False)
    path = result.joint_trajectory
    if not path.points or set(path.joint_names) != set(names) or any(
            abs(start[k]-v) > 1.e-4 for k,v in zip(path.joint_names,path.points[0].positions)):
        raise RuntimeError('Contact retreat did not start at the lifted sweep endpoint')
    return result


def stroke(node,kind,p,physical,layout,paired=False,capture=None,home_pending=None,scene=None):
    from mtc_printer_pick import move_with_lease, reverse_approach
    side = p['arm']
    state,joints = node.state(physical)
    if physical:
        if (state.get('force_control_version')!=1 or side not in state.get('joint_torque',{})
                or not node.force_motion.wait_for_service(timeout_sec=1.)):
            raise RuntimeError('Live arm torque or contact controller unavailable')
        node.pick_check()
        held = fresh_target(node)
        if not held:
            raise RuntimeError('Missing retained joint targets')
        joints.update({k:v for k,v in held[1].items() if k.startswith(side+'_joint')})
    previous = min(open_position(side),max(0.,state['raw'][side][6]))
    if p['width_mm']:
        target = finger_to_motor(side,p['width_mm']/2000)
        if not 0.<=target<=open_position(side):
            raise ValueError('Requested contact width exceeds calibrated travel')
        for i in (1,2):
            joints[f'{side}_gripper_joint{i}'] = motor_to_finger(side,target)
    prepared = (node.contact_prep.take(p,joints,layout,scene)
                if physical and paired and getattr(node,'contact_prep',None) else None)
    if prepared is not None:
        approach, payload, retreat = prepared
    else:
        set_phase(node,'PLANNING',side+' · '+kind)
        approach, payload = plan(node,p,joints,layout,paired=paired,capture=capture,home_pending=home_pending)
        retreat = plan_retreat(node,p,joints,payload,paired,layout) if direct_retreat(p) else None
    fallback = reverse_approach(approach) if approach is not None else None
    if retreat is None:
        retreat = fallback
    if home_pending is not None:
        home_pending.result()
    if physical and layout is not None:
        from printer_wrist_bed import _checked_layout, ROOT
        _checked_layout(ROOT,p['frame'],layout['revision'],layout.get('bed_revision'))
    if not physical:
        return
    if p['width_mm']:
        gripper(node,target)
    set_phase(node,'CONTACT',side+' · '+kind)
    try:
        if approach is not None:
            move_with_lease(node,approach)
        result = control(node,kind,p,payload)
        node.settle_handoff(node.pick_right)
        # Interrupted strokes recover to the original hover inside the servo.
        if result['reason'] or result.get('skipped_no_contact'):
            retreat = fallback
        if retreat is not None:
            move_with_lease(node,retreat)
    except Exception:
        # The original camera pose is no longer a valid return-path start.
        node.recovery_required = True
        raise
    if p['width_mm']:
        gripper(node,previous)
    if result['reason']:
        raise RuntimeError(result['reason'])
    if result.get('skipped_no_contact'):
        node.log('CONTACT_SKIPPED', side=side, reason='No contact within travel')
        if not paired:
            raise RuntimeError('No contact within travel. Sweep skipped and arm returned.')


def run_contact(node,job):
    from mtc_printer_pick import d555_layout
    p,side = job['contact'], job['side']
    physical = p['operation']=='run'
    node.select_arm(side)
    node.assert_scan_empty()
    job['assigned_side'] = side
    _,joints = node.state(physical)
    layout = d555_layout(p['frame']) if p['frame'].startswith('printer_') else None
    with ExitStack() as lease:
        if physical:
            node.pick_right = {k:v for k,v in joints.items() if k.startswith(node.other+'_')}
            node.route_lease('claim')
            lease.callback(node.finish_route_lease)
        stroke(node,job['destination'],p,physical,layout)
        job['plan_complete'] = True
        set_phase(node,'DONE' if physical else 'PLANNED',side+' · '+job['destination'])


def parallel_contact(pool,node,task,physical,layout,scene_pending,home_pending,*,capture=None):
    """Freeze the departure state while the caller immediately processes RGB-D."""
    import copy
    from grasp_pick import copy_robot_state

    def snapshot():
        scene = copy.copy(scene_pending.result() if scene_pending else node.route_scene())
        if physical:
            scene.robot_state = node.pick_live_start(copy_robot_state(scene.robot_state))
        return scene

    def clear():
        scene = frozen.result()
        # The Cartesian links do not use the HOME action or the grasp planner.
        stroke(node,task['kind'],task['params'],physical,layout,True,capture,home_pending,scene)

    frozen = pool.submit(snapshot)
    return frozen, pool.submit(clear)
