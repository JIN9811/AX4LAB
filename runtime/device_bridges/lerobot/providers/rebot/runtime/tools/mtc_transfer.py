"""Plan a complete GraspNet transfer on a private MoveIt/MTC scene."""
import copy
from contextlib import ExitStack, nullcontext
from retained_target import fresh_target
from itertools import product, zip_longest
import json
import math
from pathlib import Path
import re
import sys
import time
import uuid

import numpy as np
from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import SetParametersAtomically
from scipy.spatial.transform import Rotation

from grasp_mtc_bridge import MAX_CAPTURE_AGE, _pose
from mtc_empty_return import require_empty_return
from grasp_overhead import TransferCamera, capture_table
from grasp_support_scene import validate_support_scene
from grasp_surface_selection import support_region
from graspnet_mtc_pick import (confirm_full_open, grasp_choices,
                              observation_goals, plan_segments, verify_grasp_path)
from held_place import attachment_geometry, supported_release_scene
from held_route_bridge import environment_snapshot
from moveit_motion import pose, rviz_planning_scaling
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS, fk
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.gripper_assets import contact_names
from rebot_vr_mock.gripper_coordinates import model_finger_position, motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.point_place import placement_targets, release_check
from rebot_vr_mock.planning_execution import DEFAULT_GOAL_TOLERANCE_RAD, reached
from utm_specimen_faces import recorded_specimen_geometry, specimen_face_candidates

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'console'))
from rebot_tasks.mtc_spec import (ARM_TARGETS, FACE_ARM_TARGETS, FACE_GRASP_PROFILE,
                                  IDENTIFIER, decode_spec, validate_spec)
from rebot_tasks.contact import CONTACT_TYPES, decode_contact, match_overlap

SUPPORTS = {
    'table': 'table_top', 'utm_platen': 'qm100t_fixed', 'scale_pan': 'cas_scale_pan',
    'printer_left': 'ax4lab_printer_left_bed_z', 'printer_right': 'ax4lab_printer_right_bed_z',
}
OPERATIONS = ('mtc_transfer_plan', 'mtc_transfer_run')
TRANSFER_CANDIDATE_LIMIT = 60


def transfer_profile(spec, side, source, destination):
    profile = (spec or {}).get('grasp_profile')
    if profile == FACE_GRASP_PROFILE and (side not in ('left', 'right', 'auto')
                                          or (source, destination) != ('table', 'utm_platen')):
        raise ValueError('The specimen-face workflow transfers from table to UTM')
    return profile


def transfer_parameters(parameters):
    kinds = {key: ParameterType.PARAMETER_STRING for key in
             ('project_id', 'side', 'source', 'destination', 'operation')}
    kinds['revision'] = ParameterType.PARAMETER_INTEGER
    if any(p.name in ('mtc_spec', 'node_id') for p in parameters):
        kinds.update(mtc_spec=ParameterType.PARAMETER_STRING, node_id=ParameterType.PARAMETER_STRING)
    for optional in ('run_id', 'vision_backend', 'held_goal'):
        if any(p.name == optional for p in parameters):
            kinds[optional] = ParameterType.PARAMETER_STRING
    if len(parameters) != len(kinds) or {p.name for p in parameters} != set(kinds):
        raise ValueError('Expected project_id, revision, side, source, destination and operation')
    values = {}
    for p in parameters:
        if p.value.type != kinds[p.name]:
            raise ValueError(f'Invalid {p.name} type')
        values[p.name] = p.value.integer_value if p.name == 'revision' else p.value.string_value
    if not IDENTIFIER.fullmatch(values['project_id']) or values['revision'] < 1:
        raise ValueError('Invalid project ID or revision')
    source, destination = values['source'], values['destination']
    if destination in CONTACT_TYPES:
        kind, params = decode_contact(values.pop('mtc_spec', None))
        if (kind, params['frame'], params['arm'], params['operation']) != (
                destination, source, values['side'], values['operation']):
            raise ValueError('Contact node and task parameters differ')
        values['contact'] = params
        return values
    if 'held_goal' in values:
        goal = json.loads(values['held_goal'])
        if ((source, destination) != ('utm_platen', 'held_home') or not isinstance(goal, dict)
                or set(goal) != {f"{values['side']}_joint{i}" for i in range(1,7)}
                or any(type(q) not in (int, float) or not math.isfinite(q) for q in goal.values())):
            raise ValueError('Expected a complete taught arm goal for UTM pickup')
        values['held_goal'] = goal
    if source == 'held':
        if (values['side'] not in ('left', 'right') or destination not in ('utm_platen', 'printer_' + values['side'])
                or values['operation'] not in ('plan', 'run') or 'mtc_spec' not in values
                or not IDENTIFIER.fullmatch(values.get('node_id', ''))):
            raise ValueError('Held continuation requires an explicit arm and a matching destination')
        values['mtc'] = decode_spec(values.pop('mtc_spec'), physical=values['operation'] == 'run')
        expected = 'weigh_transfer' if destination == 'utm_platen' else 'held_place'
        if values['mtc'].get('grasp_profile') != expected:
            raise ValueError('Held continuation profile does not match the destination')
        return values
    if destination == 'held_home':
        from grasp_search_surfaces import PRINTERS
        backend = values.setdefault('vision_backend', 'graspnet')
        platen = source == 'utm_platen'
        if (backend not in ('graspnet', 'yolo_foundationpose') or (source not in PRINTERS and not platen)
                or values['side'] not in ('left', 'right', 'auto')
                or values['operation'] not in ('plan', 'run') or 'mtc_spec' not in values
                or not IDENTIFIER.fullmatch(values.get('node_id', ''))
                or ('run_id' in values and not IDENTIFIER.fullmatch(values['run_id']))):
            raise ValueError('Expected a registered held pickup source and node')
        wire = values.pop('mtc_spec')
        if platen and (not wire or values['side'] == 'auto' or backend != 'graspnet'):
            raise ValueError('UTM pickup needs an authored route, observation arm and GraspNet')
        if wire:
            values['mtc'] = decode_spec(wire, physical=values['operation'] == 'run')
            if values['mtc'].get('grasp_profile') != 'held_home':
                raise ValueError('Expected the held-home stage profile')
            if values['mtc'].pop('start_from_home', False):
                if platen:
                    raise ValueError('Start from HOME requires a printer observation')
                values['start_from_home'] = True
            if 'during_grasp' in values['mtc']:
                linked = values['mtc'].pop('during_grasp')
                if not isinstance(linked, dict):
                    raise ValueError('Resolve the contact task before execution')
                match_overlap(values, linked)
                values['during_grasp'] = linked
        return values
    if 'run_id' in values or 'vision_backend' in values:
        raise ValueError('run_id and vision_backend are reserved for MtcPrinterPick')
    if source not in SUPPORTS or destination not in SUPPORTS or source == destination:
        raise ValueError('Choose two different registered supports')
    if values['side'] not in ('left', 'right', 'auto') or (
            values['side'] == 'auto' and 'table' not in (source, destination)):
        raise ValueError('Automatic arm assignment requires a tabletop endpoint')
    if values['operation'] not in ('plan', 'run'):
        raise ValueError('Operation must be plan or run')
    if 'mtc_spec' in values:
        if not IDENTIFIER.fullmatch(values['node_id']):
            raise ValueError('Invalid MTC transfer node ID')
        values['mtc'] = decode_spec(values.pop('mtc_spec'), physical=values['operation'] == 'run')
        transfer_profile(values['mtc'], values['side'], source, destination)
    return values


def wait_transfer_handoff(node, timeout=1.):
    """An action result can precede the owner's next idle feedback sample."""
    deadline = time.monotonic() + timeout
    while True:
        state, _ = node.state(False)
        healthy = (state.get('enabled') and state.get('gravity_ready') and not state.get('fault')
                   and not state.get('hold_requested') and not state.get('recovery', {}).get('busy'))
        if not healthy or not any(state.get('tracking', {}).values()) or time.monotonic() >= deadline:
            node.state(True)
            return
        time.sleep(.02)


def register_transfer_service(node, group):
    def callback(req, res):
        try:
            args = transfer_parameters(req.parameters)
            if args['operation'] == 'run':
                wait_transfer_handoff(node)
            with node.lock:
                if node.busy or node.recovery_required or node.point_release_pending:
                    raise RuntimeError('Search is busy or the held specimen requires reconciliation')
                if 'contact' in args:
                    region, revision, supports = node.region, node.surface_revision, {}
                elif args['destination'] == 'held_home' and args['source'] == 'utm_platen':
                    region, revision = node.read_search_surface(args['source'])
                    supports = {}
                elif args['destination'] == 'held_home':
                    from printer_wrist_bed import _PrinterPlanningView, _checked_layout
                    root = Path(__file__).resolve().parents[1]
                    layout = _checked_layout(root, args['source'])
                    view = _PrinterPlanningView(node, root, args['source'], layout)
                    region, revision, supports = view.region, view.revision, {}
                else:
                    available = node.available_surfaces(allow_retained_utm=True)
                    source_name = args['source']
                    if source_name == 'held':
                        source_name = 'utm_platen' if args['mtc']['grasp_profile'] == 'held_place' else 'scale_pan'
                    supports = {name: available.get(name) for name in (source_name, args['destination'])}
                    missing = [name for name, value in supports.items() if value is None or value.revision is None]
                    if missing:
                        raise RuntimeError('Workcell support unavailable: ' + ', '.join(missing))
                    source = supports[source_name]
                    if source.revision != supports[args['destination']].revision:
                        raise RuntimeError('Workcell changed while resolving the transfer supports')
                    region, revision = support_region(source_name, source), source.revision
                job = dict(args, job_id=uuid.uuid4().hex, phase='QUEUED', assigned_side=None,
                           busy=True, detail='Planning complete transfer')
                utm = supports.get('utm_platen')
                if utm and utm.retained_gap:
                    job['utm_gap_reference_mm'] = round(utm.clearance_m * 1000, 3)
                previous = (node.region, node.surface_revision, node.surface_error)
                node.region, node.surface_revision, node.surface_error = region, revision, None
                try:
                    ok, detail = node.command('mtc_transfer_' + args['operation'], transfer=job)
                except Exception:
                    node.region, node.surface_revision, node.surface_error = previous
                    raise
                if not ok:
                    node.region, node.surface_revision, node.surface_error = previous
                    raise RuntimeError(detail)
            res.result.successful = True
            res.result.reason = json.dumps({key: job[key] for key in ('job_id', 'project_id', 'revision', 'node_id', 'run_id') if key in job} |
                                           {'phase': 'QUEUED'})
        except (ValueError, RuntimeError, OSError) as exc:
            res.result.reason = str(exc)
        return res

    def cancel(req, res):
        params = req.parameters
        if (len(params) != 1 or params[0].name != 'job_id' or
                params[0].value.type != ParameterType.PARAMETER_STRING or
                not re.fullmatch(r'[a-f0-9]{32}', params[0].value.string_value)):
            res.result.reason = 'Expected one transfer job_id'
            return res
        with node.lock:
            if node.mtc_transfer.get('job_id') != params[0].value.string_value:
                res.result.reason = 'Transfer job no longer matches'
                return res
            if node.mtc_transfer['busy']:
                res.result.successful, res.result.reason = node.command('stop')
            else:
                res.result.successful = True
                res.result.reason = 'Transfer already finished'
        return res

    return (
        node.create_service(SetParametersAtomically, '/grasp_search/mtc_transfer', callback, callback_group=group),
        node.create_service(SetParametersAtomically, '/grasp_search/mtc_transfer/cancel', cancel, callback_group=group),
    )


def support_signature(region):
    return np.asarray([region.x, region.y, region.z, region.yaw, *region.dimensions,
                       region.ceiling if region.ceiling is not None else 0.])


def native_support(region):
    return {'id': SUPPORTS[region.surface], 'z': region.z}


def arm_order(requested, center, frames):
    if requested != 'auto':
        return (requested,)
    return tuple(sorted(('left', 'right'), key=lambda side: float(np.linalg.norm(
        frames[side + '_base_link'][:2, 3] - center[:2]))))


def set_phase(node, phase, detail):
    from skill_markers import mark
    mark(node, phase)
    node.phase, node.detail = phase, detail
    node.publish()


def destination_points(region, side):
    offsets = ((0., 0.),)
    if region.surface == 'table':
        direction = 1 if side == 'left' else -1
        offsets += ((0., .23*direction), (-.22, .23*direction), (.22, .23*direction))
    dimensions = np.asarray(region.dimensions)
    return [np.r_[np.array([region.x, region.y]) + region.rotation() @ (np.array(offset)*dimensions), region.z]
            for offset in offsets]


def utm_grasp_order(candidates):
    """Share the planning budget across inclinations, starting shallower."""
    bands = {}
    for index, (_, target, _, _) in enumerate(candidates):
        x, y, z = target[:3, 0]
        pitch = math.degrees(math.atan2(abs(z), math.hypot(x, y)))
        bands.setdefault(int(pitch // 20), []).append(index)
    # Input order retains GraspNet's score ranking within each band.
    return (index for batch in zip_longest(*(bands[key] for key in sorted(bands)))
            for index in batch if index is not None)


def xy_error_deg(transform):
    yaw = math.atan2(transform[1, 0], transform[0, 0])
    return round(math.degrees(abs(math.remainder(yaw, math.pi/2))), 6)


def seed_table_candidates(pool, spec, side, start_joints):
    """Honor the saved solver on the face and D405 fallback paths alike."""
    from utm_specimen_faces import PREGRASP_IK_SEED, CARRY_IK_SEED
    from scale_transfer_geometry import LEFT_UTM_CARRY_SEED
    targets = {stage.get('target') for branch in spec.get('branches', ()) for stage in branch['stages']
               if stage.get('solver') == 'seeded_ompl'}
    for target in targets & {'pregrasp', 'carry'}:
        if target == 'carry':
            seed = CARRY_IK_SEED if side == 'right' else LEFT_UTM_CARRY_SEED
        elif side == 'right':
            seed = PREGRASP_IK_SEED
        else:
            seed = tuple(start_joints[f'{side}_joint{i}'] for i in range(1, 7))
        for candidate in pool:
            candidate.setdefault(target + '_seed', seed)


def transfer_candidates(node, destination, *, grasp_profile=None):
    box = node.specimen_world
    dims = np.asarray(node.pick_object.primitives[0].dimensions, dtype=float)
    # The existing full-open preset maps to two URDF carriages moving symmetrically.
    upper = min(float(node.model.find(f"joint[@name='{node.side}_gripper_joint{i}']/limit").get('upper'))
                for i in (1, 2))
    opened = min(upper, motor_to_finger(node.side, open_position(node.side)))
    if grasp_profile == FACE_GRASP_PROFILE:
        return specimen_face_candidates(box, dims, node.region, destination, opened,
                                        side=node.side, limit=TRANSFER_CANDIDATE_LIMIT)
    utm = destination.surface == 'utm_platen'
    order = utm_grasp_order(node.candidates) if utm else None
    choices, targets = grasp_choices(node.candidates, source=node.region, order=order)
    if not choices:
        raise RuntimeError('No grasp candidate approach inside source support')
    heading = math.atan2(box[1, 0], box[0, 0])
    align = -heading if utm else destination.yaw - heading
    points = destination_points(destination, node.side)
    headings = (align, align+math.pi/2, align-math.pi/2, align+math.pi)
    if utm:
        # Vary horizontal headings before spending the budget on more heights
        # for the same heading.
        yaws = tuple(dict.fromkeys((
            *(base + math.radians(offset)
              for offset, base in product((0, 15, -15, 30, -30, 45), headings)),
            0.,
        )))
        yaw_heights = sorted(product(enumerate(yaws), enumerate((.030, .055, .014))),
                             key=lambda pair: (pair[0][0] + 5 * pair[1][0], pair[1][0]))
        intents = [(points[0], yaw, height) for (_, yaw), (_, height) in yaw_heights]
    else:
        intents = list(product(points, (*headings, 0.), (.055, .030, .014)))
        intents.sort(key=lambda item: (item[1] not in headings, item[2] < .030,
                                       np.linalg.norm(item[0][:2]-points[0][:2])))
    choices.sort(key=lambda choice: choice['index'] // len(node.candidates))

    def candidate_rank(pair):
        source_rank, placement_rank = pair[0][0], pair[1][0]
        # Reserve half the UTM budget for different approaches. Placement-only
        # variants of an unreachable pregrasp fail at the very same stage.
        first_approach = utm and placement_rank == 0 and source_rank < TRANSFER_CANDIDATE_LIMIT // 2
        return not first_approach, source_rank + placement_rank, placement_rank

    combinations = sorted(product(enumerate(choices), enumerate(intents)), key=candidate_rank)
    stages, plans = [], {}
    for (_, choice), (_, (point, yaw, height)) in combinations:
        candidate, target, _, _ = targets[choice['index']]
        width = float(np.abs(target[:3, 1] @ box[:3,:3]) @ dims)
        if width/2. >= opened-.001:
            continue
        closed = model_finger_position(node.side, width/2.)
        relative = np.linalg.inv(target) @ box
        try:
            place = placement_targets(relative, box, dims, point, yaw,
                                      pre_height=height, support=destination)
        except ValueError:
            continue
        if destination.ceiling is not None:
            half_height = float(np.abs(place['object_final'][2,:3]) @ dims)/2
            if place['object_final'][2,3]+half_height+height >= destination.z+destination.ceiling:
                continue
        index = len(stages)
        stages.append(dict(choice, index=index, closed_finger=closed, carry=_pose(place['pre']),
                           place=_pose(place['final']), retreat=_pose(place['pre'])))
        plans[index] = dict(place, candidate=candidate, relative=relative, point=point,
                            dimensions=dims, target=target)
        if utm:
            plans[index]['xy_error_deg'] = xy_error_deg(place['object_settled'])
        if len(stages) == TRANSFER_CANDIDATE_LIMIT:
            break
    if not stages:
        raise RuntimeError('Specimen does not fit the destination or the selected gripper')
    if utm:
        stages.sort(key=lambda choice: plans[choice['index']]['xy_error_deg'])
    return stages, plans


def confirm_start(node, meta, reference, *, physical, planning_started_at=None, contact_return=None,
                  home_return=False):
    if node.stop_event.is_set():
        raise RuntimeError('Transfer canceled')
    _, actual = node.state(physical)
    now = time.time()
    # A fresh exposure belongs to the current stationary planning operation.
    # Solver time does not age it out; current joints and cancellation still
    # get checked on every call. A new operation must use a fresh capture.
    checked_at = now if planning_started_at is None else planning_started_at
    if not (meta['time'] <= checked_at <= now and checked_at - meta['time'] <= MAX_CAPTURE_AGE):
        raise RuntimeError('Specimen capture expired; acquire a fresh view')
    # A sweep or an empty return can deliberately leave the capture pose.
    # Compare the arm with the solved departure point, keeping the other arm fixed.
    returned = ()
    if physical and contact_return is not None:
        returned = tuple(f'{node.side}_joint{i}' for i in range(1, 7))
        goal = [contact_return[name] for name in returned]
        held = fresh_target(node)
        if not held:
            raise RuntimeError('Missing retained joint targets after HOME' if home_return
                               else 'Missing retained joint targets after contact')
        ok = reached(returned, goal, held[1], actual, DEFAULT_GOAL_TOLERANCE_RAD + 1e-12)
        node.log('PICK_HOME_RETURN' if home_return else 'CONTACT_RETURN', side=node.side, reached=ok, target_rad=goal,
                 measured_rad=[actual[k] for k in returned],
                 capture_rad=[reference[k] for k in returned])
        if not ok:
            raise RuntimeError('HOME return missed the planned pickup start' if home_return
                               else 'Contact return missed the planned pickup start')
    if any(abs(actual[name]-value)>.02 for name, value in reference.items()
           if '_gripper_joint' not in name and name not in returned):
        raise RuntimeError('An arm moved after the planned capture')
    return actual


def planned_arm_targets(report, paths, spec, *, physical):
    arm_targets = FACE_ARM_TARGETS if (spec or {}).get('grasp_profile') == FACE_GRASP_PROFILE else ARM_TARGETS
    targets = report.get('arm_stages', arm_targets if spec is None else None)
    if (not isinstance(targets, (list, tuple)) or len(targets) != len(paths)
            or any(target not in arm_targets for target in targets)):
        raise RuntimeError('Invalid arm trajectory order returned by MTC')
    if spec is not None:
        graph = report.get('mtc_graph')
        stages = graph.get('stages', []) if isinstance(graph, dict) else []
        branch_id = next((stage['id'] for stage in stages if stage.get('type') == 'SerialContainer'
                          and stage.get('parent') == 'fallbacks'), None)
        branch = next((branch for branch in spec['branches'] if branch['id'] == branch_id), None)
        if branch is None:
            raise RuntimeError('The native plan did not resolve a saved MTC candidate branch')
        steps = [stage['id'] for stage in stages if stage.get('parent') == branch_id]
        expected = [stage['target'] for stage in branch['stages'] if stage.get('target') in arm_targets]
        if steps != [stage['id'] for stage in branch['stages']] or list(targets) != expected:
            raise RuntimeError('The native plan does not match the saved MTC stage order')
    if physical and tuple(targets) != arm_targets:
        raise RuntimeError('Physical transfer requires the monitored pick and placement sequence')
    return targets


def prepare_recorded_grasp(node, placement, trajectory, start_joints):
    """Use the planned insertion endpoint for the scene's rigid attachment."""
    path = trajectory.joint_trajectory
    endpoint = dict(start_joints)
    endpoint.update(zip(path.joint_names, path.points[-1].positions, strict=True))
    tcp = fk(node.model, endpoint)[node.side+'_tcp']
    attachment = node.place_attachment(tcp)
    attachment.touch_links = contact_names((node.side,), fingers_only=True)
    placement['attachment'] = attachment
    relative = np.linalg.inv(tcp) @ node.specimen_world
    placement['closed_jaw'] = .5 * float(np.abs(relative[1, :3]) @ placement['dimensions'])


def table_observation_region(source, center):
    if not source.contains_xy(center):
        raise ValueError('Overhead specimen lies outside the registered table')
    # The camera can look toward an edge. The actual detection and grasp still
    # use the registered work surface as the ROI.
    return Region(x=float(center[0]), y=float(center[1]), size=.24, z=source.z, surface='table')


def capture_transfer_wrist(node, index):
    node.capture_frames = []
    set_phase(node, 'CAPTURE', f'Register the specimen from the {node.side} D405')
    node.capture(index, infer=False, publish_raw=False)
    meta = node.capture_frames[-1]['meta']
    if meta.get('side') != node.side or meta.get('serial') != CAMERA_SERIALS[node.side]:
        raise RuntimeError(f'Transfer requires the registered {node.side} D405 frame')
    node.log('TRANSFER_GRASP_INPUT', side=node.side, camera='D405', serial=meta['serial'])
    return meta


def observe_transfer_wrist(node, center, lease, scaling, index=0):
    """D555 aims the wrist. The registered D405 frame defines the pick geometry."""
    region = table_observation_region(node.region, center)
    velocity, acceleration = scaling
    set_phase(node, 'OBSERVATION_PLANNING', 'Plan the D405 observation pose')
    views = observation_goals(region, node.tcp_camera)
    # Start at the measured right-arm view or its opposite wrist roll for the
    # left arm. The full set remains available if that pose is unreachable.
    preferred = 10 if node.side == 'right' else 5
    views.sort(key=lambda view: view['index'] != preferred)
    viewpoint, (path,) = plan_segments(node, 'observe', candidates=views, publish_path=False,
                                      joint_velocity_scale=velocity, joint_acceleration_scale=acceleration)
    node.log('TRANSFER_D405_VIEW_PLANNED', side=node.side, viewpoint=viewpoint)
    node.route_lease('claim')
    lease.callback(node.finish_route_lease)
    node.pick_gripper(True)
    set_phase(node, 'OBSERVE', f'Move the {node.side} wrist camera into view')
    path.joint_trajectory.header.frame_id = 'object-scan:' + node.route_lease_token
    node.pick_run_trajectory(path, for_capture=True)
    return capture_transfer_wrist(node, index)


def run_transfer(node, job):
    if 'contact' in job:
        from mtc_contact import run_contact
        return run_contact(node, job)
    if job['source'] == 'held':
        from mtc_weigh_transfer import run_weigh_transfer
        return run_weigh_transfer(node, job)
    if job['destination'] == 'held_home':
        from mtc_printer_pick import run_printer_pick
        return run_printer_pick(node, job)
    with ExitStack() as lease:
        return run_transfer_job(node, job, lease)


def run_transfer_job(node, job, lease):
    preview = job['operation'] == 'plan'
    spec = job.get('mtc')
    if spec is not None:
        validate_spec(spec, physical=not preview)
    profile = transfer_profile(spec, job['side'], job['source'], job['destination'])
    recorded = profile == FACE_GRASP_PROFILE
    scaling = rviz_planning_scaling()
    velocity, acceleration = scaling
    specimen_options = {'measured_fingers_only': True, 'specimen_geometry': recorded_specimen_geometry} if recorded else {}
    rules = {'mtc': spec} if spec is not None else {}
    destination, _ = node.read_search_surface(job['destination'])
    expected = support_signature(destination)
    last_support_check = 0.

    def check_support(*, force=False):
        nonlocal last_support_check
        now = time.monotonic()
        if not force and now-last_support_check < .2:
            return
        try:
            current, _ = node.read_search_surface(job['destination'])
        except RuntimeError as exc:
            if not recorded or str(exc) != 'utm_platen unavailable in the current workcell':
                raise
            # The UTM model retains its last applied crosshead position when
            # serial drops. At motion boundaries check that scene geometry.
            if force:
                validate_support_scene(node.route_scene(), destination)
            last_support_check = now
            return
        if not np.allclose(support_signature(current), expected, atol=.001, rtol=0):
            raise RuntimeError('Transfer destination or clearance changed; plan again')
        last_support_check = now

    node.assert_scan_empty()
    check_support(force=True)
    validate_support_scene(node.route_scene(), destination)
    status, joints = node.state(not preview)
    fixed_meta = None
    center = np.array([node.region.x, node.region.y, node.region.z])
    set_phase(node, 'CAPTURE', f"Observe {job['source']} while arms remain stationary")
    if job['source'] == 'table' and (recorded or (node.a.output/'tracking.enabled').is_file()):
        try:
            fixed_meta = capture_table(node, joints, infer=False)
            center = np.asarray(fixed_meta['world_center'])
        except (RuntimeError, ValueError, OSError) as exc:
            if node.stop_event.is_set():
                raise
            node.log('TRANSFER_OVERHEAD_UNAVAILABLE', reason=str(exc))
    sides = arm_order(job['side'], center, fk(node.model, joints))
    errors = []
    selected = None
    for index, side in enumerate(sides):
        if node.stop_event.is_set():
            raise RuntimeError('Transfer canceled')
        if not preview and side in status.get('released_sides', []):
            errors.append(f'{side}: torque is released')
            continue
        arm_lease = ExitStack()
        observed = False
        try:
            check_support(force=True)
            node.require_current_surface()
            node.select_arm(side)
            node.wait_wrist_ready()
            node.pick_right = {n:v for n,v in joints.items() if n.startswith(node.other+'_')}
            observed = not preview and fixed_meta is not None
            if observed:
                meta = observe_transfer_wrist(node, center, arm_lease, scaling, index)
            else:
                meta = capture_transfer_wrist(node, index)
            if not recorded:
                node.infer_fused(yaw_samples=12, sample_tilts=True, apply_scene=False)
            if not node.candidates and not recorded:
                raise RuntimeError('No grasp candidates in stationary RGB-D view')
            reference = meta['joints']
            planning_started_at = time.time()
            start_joints = confirm_start(node, meta, reference, physical=not preview)
            specimen = node.pick_world_object(apply=False, **specimen_options)
            choices, placements = (transfer_candidates(node, destination, grasp_profile=profile)
                                   if recorded else transfer_candidates(node, destination))
            set_phase(node, 'PLANNING', f'{side}: solve MTC transfer stages')
            scene = node.route_scene()
            for attempt in range(2):
                planned_environment = environment_snapshot(scene) if not preview else None
                if not preview:
                    scene.robot_state = node.pick_live_start(scene.robot_state)
                def solve(pool):
                    if recorded:
                        seed_table_candidates(pool, spec, side, start_joints)
                    return plan_segments(node, 'transfer', preview_object=specimen, publish_path=preview,
                        measured_start=start_joints if preview else None, scene_override=scene,
                        supports=(destination,), candidates=pool,
                        source_support=native_support(node.region), destination_support=native_support(destination),
                        joint_velocity_scale=velocity, joint_acceleration_scale=acceleration,
                        cartesian_velocity_scale=velocity, cartesian_acceleration_scale=acceleration,
                        **rules)
                if recorded and attempt == 0:
                    from graspnet_mtc_pick import plan_grasp_preferences
                    def alternatives():
                        if node.stop_event.is_set():
                            raise RuntimeError('Transfer canceled')
                        node.log('GRASP_PREFERENCE_FALLBACK', side=side,
                                 reason='No full route for preferred face-aligned poses')
                        # Reuse this D405 exposure; no extra robot move/capture.
                        node.infer_fused(yaw_samples=12, sample_tilts=True, apply_scene=False)
                        pool, details = transfer_candidates(node, destination)
                        for goal in pool:
                            goal['hover'] = _pose(details[goal['index']]['hover'])
                        return pool, details
                    try:
                        solved, family = plan_grasp_preferences(solve, (choices, placements), alternatives)
                    except RuntimeError as error:
                        if node.stop_event.is_set() or not str(error).startswith('MTC planning failed:'):
                            raise
                        from utm_specimen_faces import overhead_table_candidates
                        opened = motor_to_finger(side, open_position(side))
                        dims = np.asarray(node.pick_object.primitives[0].dimensions)
                        family = overhead_table_candidates(node.specimen_world, dims, node.region,
                                                           destination, opened, side)
                        if not family[0]:
                            raise
                        node.log('MTC_TABLE_OVERHEAD_FALLBACK', side=side, candidates=len(family[0]))
                        solved = solve(family[0])
                    (winner, paths, report), (choices, placements) = solved, family
                else:
                    winner, paths, report = solve(choices)
                check_support(force=True)
                if preview:
                    break
                if not observed and attempt == 0:
                    node.route_lease('claim')
                    arm_lease.callback(node.finish_route_lease)
                scene = node.route_scene()
                start_joints = confirm_start(node, meta, reference, physical=True,
                                             planning_started_at=planning_started_at)
                if environment_snapshot(scene) == planned_environment:
                    break
                if attempt:
                    raise RuntimeError('Collision environment changed again after replanning')
                node.log('MTC_TRANSFER_REPLAN', side=side, reason='Collision environment changed')
                set_phase(node, 'PLANNING', f'{side}: replan with the updated MoveIt scene')
                specimen = node.pick_world_object(apply=False, **specimen_options)
            arm_targets = planned_arm_targets(report, paths, spec, physical=not preview)
            selected = placements[winner]
            if recorded and not preview:
                prepare_recorded_grasp(node, selected, paths[arm_targets.index('grasp')], start_joints)
                # Prepare the detached scene with the planned placement, as in
                # the recorded transfer. Do not rebuild it with the arm holding
                # the specimen on the platen.
                released = copy.deepcopy(specimen)
                released.world.collision_objects[0].primitive_poses = [pose(selected['object_settled'])]
                selected['release_scene'] = supported_release_scene(released)
            if node.region.surface == 'table':
                for target, path in zip(arm_targets, paths, strict=True):
                    if target == 'grasp':
                        verify_grasp_path(node, start_joints, path,
                                          insertion_axis=selected['target'][:3, 0])
            if preview and not recorded:
                confirm_start(node, meta, reference, physical=False, planning_started_at=planning_started_at)
            lease.enter_context(arm_lease.pop_all())
            break
        except Exception as exc:
            # The entry boundary, not a list of camera or planner exceptions, defines an empty observation.
            if node.stop_event.is_set():
                raise
            selected = None
            errors.append(f'{side}: {exc}')
            node.log('TRANSFER_ARM_REJECTED', side=side, reason=str(exc))
            started_observation = observed and getattr(node, 'route_lease_token', None) is not None
            uncertain_motion = getattr(node, 'moving', False)
            arm_lease.close()
            if uncertain_motion or getattr(node, 'route_cleanup_token', None):
                node.recovery_required = True
                raise
            if started_observation:
                try:
                    require_empty_return(node, side)
                    check_support(force=True)
                    node.go_home('home_' + side)
                    status, joints = node.state(True)
                except Exception as home_error:
                    node.recovery_required = True
                    raise RuntimeError(f'{exc}; empty return unconfirmed: {home_error}') from home_error
        finally:
            arm_lease.close()
    if selected is None:
        raise RuntimeError('No arm has a complete transfer route: ' + '; '.join(errors))
    job['assigned_side'] = node.side
    if 'place' in arm_targets and 'xy_error_deg' in selected:
        job['xy_error_deg'] = selected['xy_error_deg']
    if report.get('mtc_graph') is not None:
        job['mtc_graph'] = report['mtc_graph']
    node.grasp_goal_side = None if preview else node.side
    from grasp_candidate_display import select_planned_grasp
    select_planned_grasp(node, selected['candidate'], selected['target'],
                         width=float(np.abs(selected['target'][:3, 1] @ node.specimen_world[:3, :3])
                                     @ selected['dimensions']))
    node.log('MTC_TRANSFER_PLANNED', job_id=job['job_id'], side=node.side, stages=list(arm_targets),
             destination_point_m=selected['point'].tolist(), source=job['source'], destination=job['destination'],
             xy_error_deg=job.get('xy_error_deg'))
    if preview:
        reference = job.get('utm_gap_reference_mm')
        detail = f'{node.side}: collision-checked MTC plan ready'
        if reference is not None:
            detail += f' using the retained UTM gap ({reference:g} mm)'
        if 'xy_error_deg' in job:
            detail += f" · XY deviation {job['xy_error_deg']:g}°"
        set_phase(node, 'PLANNED', detail)
        return

    try:
        with (TransferCamera(node.run_dir, node.log) if recorded else nullcontext()) as camera:
            execute_transfer(node, selected, dict(zip(arm_targets, paths, strict=True)), destination,
                             check_support, recorded=recorded, camera=camera)
    except Exception:
        if node.moving or node.point_release_pending or node.scene_has_payload:
            node.recovery_required = True
        raise


def execute_transfer(node, placement, route, destination, check_support, *, recorded=False, camera=None):
    def check():
        status, joints = node.pick_check()
        if node.side in status.get('released_sides', []):
            raise RuntimeError(f'{node.side} torque is released')
        check_support()
        return status, joints

    def move(stage, trajectory, *, after_release=False, settle=True):
        set_phase(node, stage, f'{node.side}: {stage.lower()} on checked MTC path')
        trajectory.joint_trajectory.header.frame_id = 'object-scan:' + node.route_lease_token
        node.pick_run_trajectory(trajectory, check=node.pick_check if after_release else check, settle=settle)
        if camera is not None and stage in ('PREGRASP', 'LIFT', 'CARRY', 'HOME'):
            camera.mark(stage)

    status, _ = check()
    validate_support_scene(node.route_scene(), destination)
    if recorded:
        # The D405 observation already opened and synchronized the jaws.
        if status['raw'][node.side][6] < open_position(node.side) - math.radians(5):
            node.pick_gripper(True)
        node.pick_world_object(apply=True, measured_fingers_only=True, specimen_geometry=recorded_specimen_geometry)
    else:
        node.pick_world_object(apply=True)
        node.pick_gripper(True)
        confirm_full_open(node)
    move('PREGRASP', route['pregrasp'])
    # Execute the route solved from the D405 observation. Motion arrival and
    # gripper contact are confirmed by their existing execution endpoints.
    move('APPROACH', route['grasp'])
    set_phase(node, 'CLOSE', 'Wait for gripper contact')
    if camera is not None:
        camera.mark('CLOSE')
    if not node.pick_gripper(False):
        raise RuntimeError('Grasp contact was not detected')
    try:
        if recorded:
            node.pick_attach_object(attachment=placement['attachment'])
        else:
            node.pick_attach_object()
    except Exception:
        node.recovery_required = True
        raise
    if not recorded:
        _, relative, dims = attachment_geometry(node.place_state(), node.side)
        # This branch attaches newly measured geometry: collision-check that
        # geometry on the existing held path without an arbitrary pose gate.
        plan_segments(node, 'validate_transfer', held_paths=[route[target] for target in ('lift', 'carry', 'place')],
                      supports=(destination,), source_support=native_support(node.region))
    # Each action already confirms its endpoint and owner idle. The extra
    # dwell is for boundaries that need a stable capture, release, or final pose.
    move('LIFT', route['lift'], settle=not recorded)
    move('CARRY', route['carry'], settle=False)
    if recorded:
        move('DESCEND', route['hover'], settle=False)
        check_support(force=True)
    move('TOUCHDOWN' if recorded else 'DESCEND', route['place'])

    point = placement['point']
    if recorded:
        released = placement['release_scene']
    else:
        check_support(force=True)
        _, joints = check()
        actual = fk(node.model, joints)[node.side+'_tcp']
        info = release_check(actual, relative, dims, point, placement['face_axis'],
                             placement['face_sign'], contact=True, support=destination)
        node.log('MTC_TRANSFER_RELEASE_GEOMETRY', **info)
        opens = model_finger_position(node.side, motor_to_finger(node.side, open_position(node.side)))
        node.pick_open_fingers = {f'{node.side}_gripper_joint{i}': opens for i in (1, 2)}
        state = node.place_state()
        node.check_point_opening(state)
        released = supported_release_scene(node.released_scene(state, actual, point))
        plan_segments(node, 'validate_retreat', trajectory_to_check=route['retreat'],
                      scene_override=released, supports=(destination,), destination_support=native_support(destination))

    set_phase(node, 'RELEASE', 'Open gripper at verified placement pose')
    pending = node.a.output/'placement-release-pending.json'
    pending.write_text(json.dumps({'point':point.tolist(), 'side':node.side, 'job_id':node.mtc_transfer['job_id']}))
    node.point_release_pending = True
    check()
    node.pick_gripper(True)
    if not recorded:
        confirm_full_open(node)
    node.release_point_scene(released, {'reference':np.array(node.specimen_world)})
    node.point_release_pending = False
    pending.unlink(missing_ok=True)
    if camera is not None:
        camera.mark('RELEASE')
    move('RETREAT', route['retreat'], after_release=recorded, settle=not recorded)
    if recorded:
        move('HOME', route['home'], after_release=True)
        set_phase(node, 'DONE', f'{node.side}: placed on {destination.surface} and returned home')
    else:
        set_phase(node, 'DONE', f'{node.side}: transferred to {destination.surface}')
