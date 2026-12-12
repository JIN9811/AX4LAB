"""Plan or execute a measured D405 printer pickup through the existing MTC worker."""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import copy
import json
import math
import time

from moveit_msgs.srv import ApplyPlanningScene
import numpy as np

from grasp_mtc_bridge import _pose
from grasp_candidate_display import select_planned_grasp
from grasp_pick import read_robot_state
from grasp_search_surfaces import BED_ZERO_MM
from graspnet_mtc_pick import plan_segments
from specimen_face_grasp import specimen_face_choices
from held_route_bridge import environment_snapshot
from moveit_motion import rviz_planning_scaling
from mtc_transfer import confirm_start, native_support, set_phase
from printer_graspnet import prepare, register_observation
from printer_wrist_bed import (FRONT_Y, ROOT, PrinterObservation, _checked_layout, _printer,
                              _PrinterPlanningView, _require_view, plan_observation)
from rebot_vr_mock.foundation_grasp import load_result
from rebot_vr_mock.grasp_geometry import fk, grasp_targets
from rebot_vr_mock.gripper_assets import payload_attachments, replace_payload
from rebot_vr_mock.gripper_coordinates import model_finger_position, motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from specimen_observation import capture_frame

ARM_STAGES = ('pregrasp', 'grasp', 'lift', 'exit', 'home')
OBSERVATION_STAGES = (*ARM_STAGES[:-1], 'observation')


def d555_layout(printer):
    layout = _checked_layout(ROOT, printer)
    entity = next(e for e in layout['entities'] if e['id'] == printer)
    if not str(entity.get('source', '')).lower().startswith('d555'):
        raise RuntimeError(f'{printer}: apply its D555 registration before planning an exterior view')
    return layout


def publish_target(node, folder, mask, camera):
    with np.load(folder / 'rgbd.npz', allow_pickle=False) as frame:
        points = frame['xyz'][mask] @ camera[:3, :3].T + camera[:3, 3]
        node.fused = (points, frame['color'][mask], np.ones(len(points), dtype=bool))
    node.publish_capture(folder, target_mask=mask, world_camera=camera)


def graspnet_observation(node, folder, region, layout, measurement, printer, reference, fixed_placement=False):
    mask, camera, detection = prepare(folder, layout, measurement, printer)
    if detection.get('table_registration'):
        node.log('TABLE_REGISTRATION', **detection['table_registration'])
    np.save(folder / 'target-mask.npy', mask)
    publish_target(node, folder, mask, camera)
    set_phase(node, 'INFER', f'{node.side}: loaded GraspNet on D405 depth')
    node.subprocess([str(node.a.runtime / 'venv/bin/python'), str(ROOT / 'tools/graspnet_infer.py'),
                     '--runtime', str(node.a.runtime), '--capture', str(folder),
                     '--target-mask', str(folder / 'target-mask.npy'), '--yaw-samples', '12',
                     '--sample-tilts'], 90)
    node.candidates = []
    for grasp in np.load(folder / 'grasps.npy', allow_pickle=False):
        try:
            target, pregrasp = grasp_targets(grasp, camera, .08)
        except ValueError:
            continue
        if region.contains(target[:3, 3]):
            node.candidates.append((grasp, target, pregrasp, reference))
    if not node.candidates:
        raise RuntimeError('GraspNet found no candidate above the selected printer bed')
    # Anchor the observed box to the measured support plane. The visible side
    # and top samples can miss the bottom edge inside the printer.
    def touch_bed(transform, dimensions, z):
        top = transform[2, 3] + dimensions[2] / 2
        dimensions[2] = top - z
        transform[2, 3] = z + dimensions[2] / 2
        return transform, dimensions

    specimen = node.pick_world_object(apply=False, measured_fingers_only=True, specimen_geometry=touch_bed)
    ik_reference = {name: model_finger_position(name.split('_', 1)[0], value)
                    if '_gripper_joint' in name else value for name, value in reference.items()}
    # Reuse the existing exact-IK screen. Unreachable high-score orientations
    # must not fill all 60 slots with near-identical distance/roll variants.
    opened = model_finger_position(node.side, motor_to_finger(node.side, open_position(node.side)))
    screened_at, queries = time.monotonic(), 0
    def reachable(target):
        nonlocal queries
        queries += 1
        return node.pick_candidate_reachable(target, target, joints=ik_reference)
    choices, targets = specimen_face_choices(node.specimen_world,
        np.asarray(node.pick_object.primitives[0].dimensions), region, opened, candidates=node.candidates, side=node.side,
        fixed_placement=fixed_placement, reachable=reachable)
    node.log('MTC_PRINTER_IK_SCREENED', seconds=time.monotonic()-screened_at,
             queries=queries, candidates=len(choices))
    return specimen, choices, targets, detection['depth_points']


def foundation_observation(node, folder, region, layout, measurement, printer, reference, fixed_placement=False):
    meta, camera, bed = register_observation(folder, layout, measurement, printer)
    if (meta['side'] != node.side or region.surface != printer
            or not np.allclose(bed[:2, 3], [region.x, region.y], atol=1e-6, rtol=0)
            or not np.allclose(bed[:2, :2], region.rotation(), atol=1e-6, rtol=0)
            or abs(bed[2, 3] - region.z) > .002):
        raise ValueError('D405 capture and measured bed must match the applied printer region')
    roi = folder / 'printer-region.json'
    roi.write_text(json.dumps({'region': region.dump()}, allow_nan=False))
    yolo = folder / 'yolo'
    set_phase(node, 'INFER', f'{node.side}: segment specimen on the measured printer bed with YOLO')
    node.subprocess([str(node.a.yolo_runtime / 'venv/bin/python'), str(ROOT / 'tools/yolo_grasp_infer.py'),
                     '--capture', str(folder), '--output', str(yolo), '--upstream', str(node.a.yolo_upstream),
                     '--config', str(node.a.yolo_config), '--region', str(roi), '--instance-only'], 90)
    detection = json.loads((yolo / 'detection.json').read_text())
    mask_file = yolo / 'target-mask.npy'
    mask = np.load(mask_file, allow_pickle=False)
    with np.load(folder / 'rgbd.npz', allow_pickle=False) as frame:
        valid = frame['mask']
        if (detection.get('detected') is not True or detection.get('source_capture') != str(folder.resolve())
                or mask.dtype != bool or mask.shape != valid.shape or (mask & ~valid).any() or mask.sum() < 45
                or not region.contains(frame['xyz'][mask] @ camera[:3, :3].T + camera[:3, 3]).all()):
            raise ValueError('YOLO mask must locate one depth-supported specimen in this D405 bed capture')
    np.save(folder / 'target-mask.npy', mask)
    publish_target(node, folder, mask, camera)
    fp = folder / 'foundationpose'
    set_phase(node, 'FOUNDATIONPOSE', f'{node.side}: fit registered specimen STL to D405 RGB-D')
    node.subprocess([str(node.a.foundation_runtime / 'venv/bin/python'), str(ROOT / 'tools/foundationpose_infer.py'),
                     '--capture', str(folder), '--mask', str(mask_file), '--output', str(fp),
                     '--upstream', str(node.a.foundation_runtime / 'FoundationPose'),
                     '--config', str(node.a.foundation_config), '--region', str(roi)], 120)
    result = load_result(fp / 'result.json', folder)
    config = json.loads(node.a.foundation_config.read_text())
    if (result['config'] != config or result['mesh_sha256'] != config['mesh_sha256']
            or result['region'] != region.dump() or result['mask'] != str(mask_file.resolve())
            or not np.allclose(camera @ result['object_camera'], result['object_world'], atol=1e-6, rtol=0)):
        raise ValueError('FoundationPose result must match the registered STL, D405 frame and printer bed')
    geometry = result['geometry']
    rows = json.loads((fp / 'candidates.json').read_text())
    if len(rows) != result['candidate_count']:
        raise ValueError('Incomplete FoundationPose grasp candidates')
    box_center = np.asarray(geometry['box_world'])[:3, 3]
    corners = np.asarray(geometry['corners_world'])
    bottom_range = config['table_bottom_range_m']
    if not region.contains_xy(corners).all() or not bottom_range[0] <= corners[:, 2].min() - region.z <= bottom_range[1]:
        raise ValueError('FoundationPose CAD box lies outside the selected printer bed')
    gap = config['approach']['pregrasp_offset_m']
    candidates, choices, targets = [], [], {}
    for row in rows:
        # Model candidates are already world-frame TCPs, centred on the CAD
        # box with the jaw offset. The STL origin need not be at its centre.
        target, pre = np.asarray(row['target']), np.asarray(row['pre'])
        grasp = np.asarray(row['grasp'])
        grasp_pose, pre_pose = _pose(target), _pose(pre)
        jaw = target[:3, 1]
        center = target[:3, 3] + jaw * row['approach']['jaw_center_offset_m']
        width = np.ptp(corners @ jaw)
        if (row.get('backend') != 'yolo_foundationpose' or row.get('source') != str(folder.resolve())
                or row.get('joints') != reference or grasp.shape != (17,) or not np.isfinite(grasp).all()
                or not np.allclose(center, box_center, atol=1e-6, rtol=0)
                or not np.isclose(grasp[1], width, atol=1e-6, rtol=0)
                or not np.allclose(pre[:3, :3], target[:3, :3], atol=1e-6, rtol=0)
                or not np.allclose(target[:3, 3] - pre[:3, 3], target[:3, 0] * gap, atol=1e-6, rtol=0)):
            raise ValueError('FoundationPose grasp does not match its CAD box, approach or D405 capture')
        if not region.contains(target[:3, 3]) or not region.approach_clear(target, pre):
            continue
        index = len(candidates)
        candidates.append((grasp, target, pre, reference))
        choices.append(dict(index=index, pregrasp=pre_pose, grasp=grasp_pose))
        targets[index] = (index, target, row['approach']['flipped'], gap)
    if not candidates:
        raise ValueError('No CAD grasp fits the observed specimen on the selected printer bed')
    node.specimen_model = geometry
    node.candidates = candidates
    specimen = node.pick_world_object(apply=False, measured_fingers_only=True, cad_geometry=geometry)
    return specimen, choices, targets, int(mask.sum())


def placement_candidates(node, candidates, targets):
    """Avoid solving pickup paths whose connected placement already cannot fit."""
    from grasp_place import matrix
    from scale_transfer_geometry import scale_transfer_supported
    started = time.monotonic()
    scale, _ = node.read_search_surface('scale_pan')
    destination, _ = node.read_search_surface('utm_platen')
    obj = node.pick_object
    world = matrix(obj.pose) @ matrix(obj.primitive_poses[0])
    dimensions = np.asarray(obj.primitives[0].dimensions)
    decisions, retained = {}, []
    for choice in candidates:
        if node.stop_event.is_set():
            raise InterruptedError('MTC planning canceled')
        target = targets[choice['index']][1]
        key = target.tobytes()
        if key not in decisions:
            decisions[key] = scale_transfer_supported(np.linalg.inv(target) @ world, node.specimen_world,
                dimensions, scale, destination, node.side, choice['closed_finger'])
        if decisions[key]:
            retained.append(choice)
    node.log('MTC_PLACEMENT_GEOMETRY_SCREENED', seconds=time.monotonic()-started,
             candidates=len(candidates), retained=len(retained), unique_contacts=len(decisions))
    if not retained:
        raise RuntimeError('MTC planning failed: no grasp completes the connected placement')
    return retained


def specimen_route(node, observation, view, measurement, scaling, *, capture, physical, vision_backend='graspnet', mtc=None,
                   continuation=None):
    printer = observation.printer
    layout = _checked_layout(ROOT, printer, view.revision, view.bed_revision)
    folder, meta = capture
    reference = meta['joints']
    confirm_start(node, meta, reference, physical=physical)
    if vision_backend == 'yolo_foundationpose':
        infer = foundation_observation
    elif vision_backend == 'graspnet':
        infer = graspnet_observation
    else:
        raise ValueError(f'Unsupported printer vision backend: {vision_backend}')
    node.candidates, node.specimen_model, node.candidate_backend = [], None, None
    specimen, choices, targets, depth_points = infer(node, folder, view.region, layout, measurement, printer, reference)
    # Use the registered printer collision model; depth selects the specimen only.
    node.candidate_backend = vision_backend
    dimensions = np.asarray(node.pick_object.primitives[0].dimensions)
    box_rotation = node.specimen_world[:3, :3]
    opened = model_finger_position(node.side, motor_to_finger(node.side, open_position(node.side)))
    candidates = []
    if not choices:
        raise RuntimeError('No collision-free reachable grasp orientation on the observed specimen')
    for choice in choices:
        _, target, _, _ = targets[choice['index']]
        # Fingers travel symmetrically along TCP Y. Plan using the specimen's
        # measured projection and reserve clearance for the fully open jaws.
        finger = .5 * float(np.abs(target[:3, 1] @ box_rotation) @ dimensions)
        if 0 < finger < opened - .002:
            candidates.append(dict(choice, closed_finger=finger))
    if not candidates:
        raise RuntimeError('No measured specimen grasp fits the gripper opening')
    if continuation is not None and continuation.get('mtc', {}).get('grasp_profile') == 'weigh_transfer':
        candidates = placement_candidates(node, candidates, targets)
    needs_observation = mtc is not None and any(stage.get('target') == 'observation'
        for branch in mtc['branches'] for stage in branch['stages'])
    observation_joints = ({f'{node.side}_joint{i}': float(reference[f'{node.side}_joint{i}']) for i in range(1,7)}
                          if needs_observation else {})

    body, _ = _printer(layout, printer)
    outward = -body[:3, 1].copy()
    outward[2] = 0.
    outward /= np.linalg.norm(outward)
    outside = (body @ [0., FRONT_Y - .100, 0., 1.])[:3]
    planning_started_at = time.time()
    start = confirm_start(node, meta, reference, physical=physical)
    scene = node.route_scene()
    environment = environment_snapshot(scene)
    if physical:
        scene.robot_state = node.pick_live_start(scene.robot_state)
    velocity, acceleration = scaling
    set_phase(node, 'PLANNING', f'{node.side}: solve the saved pickup route and connected placement')
    while candidates:
        if node.stop_event.is_set():
            raise InterruptedError('MTC planning canceled')
        winner, paths, report = plan_segments(
            view, 'printer_pick_home', preview_object=specimen, candidates=candidates, scene_override=scene,
            measured_start=None if physical else start, source_support=native_support(view.region),
            printer_exit_direction=outward.tolist(), printer_exit_plane_m=float(outside @ outward),
            observation_joints=observation_joints,
            joint_velocity_scale=velocity, joint_acceleration_scale=acceleration,
            cartesian_velocity_scale=velocity, cartesian_acceleration_scale=acceleration,
            **({'mtc': mtc} if mtc is not None else {}))
        if continuation is None:
            break
        try:
            closed = next(choice['closed_finger'] for choice in candidates if choice['index'] == winner)
            prepare_continuation(node, continuation, specimen, scene, paths, report, closed)
            break
        except RuntimeError as error:
            if not str(error).startswith('MTC planning failed:'):
                raise
            node.log('MTC_GRASP_PLACEMENT_REJECTED', candidate=winner, reason=str(error))
            # A shorter approach to the same contact cannot repair placement.
            rejected = targets[winner][1]
            candidates = [choice for choice in candidates
                          if not np.allclose(targets[choice['index']][1], rejected, atol=1e-6, rtol=0)]
            if not candidates:
                raise RuntimeError('MTC planning failed: no grasp completes the connected placement') from error
    if (physical and tuple(report.get('arm_stages', ())) not in (ARM_STAGES, ARM_STAGES[:-1], OBSERVATION_STAGES, (*OBSERVATION_STAGES,'home'))) or not isinstance(report.get('mtc_graph'), dict):
        raise RuntimeError('MTC returned an incomplete printer pickup')
    confirm_start(node, meta, reference, physical=physical, planning_started_at=planning_started_at)
    if environment_snapshot(node.route_scene()) != environment:
        raise RuntimeError('Workcell collision geometry changed while solving printer pickup')
    candidate, target, _, _ = targets[winner]
    closed = next(choice['closed_finger'] for choice in candidates if choice['index'] == winner)
    select_planned_grasp(node, candidate, target, width=2 * closed)
    node.log('MTC_PRINTER_PICK_PLANNED', side=node.side, printer=printer, candidate=winner,
             points=depth_points, vision_backend=vision_backend, stages=report['arm_stages'],
             grasp_tcp=target.tolist(), tcp_specimen=(np.linalg.inv(target) @ node.specimen_world).tolist(),
             jaw_level_deg=math.degrees(math.asin(float(np.clip(abs(target[2,1]),0.,1.)))),
             continuation_preplanned=continuation is not None)
    return specimen, target, closed, dict(zip(report['arm_stages'], paths, strict=True)), report


def prepare_continuation(node, job, specimen, scene, paths, report, closed):
    """Use the table's held-transform placement solve before touching the object."""
    from mtc_continuation import continuation_key
    from mtc_weigh_transfer import run_weigh_transfer
    route = dict(zip(report['arm_stages'], paths, strict=True))
    grasp_state = node.pick_end_state(scene.robot_state, route['grasp'])
    q = dict(zip(grasp_state.joint_state.name, grasp_state.joint_state.position))
    attachment = node.place_attachment(fk(node.model, q)[node.side + '_tcp'])
    future = copy.copy(scene)
    future.world = copy.copy(scene.world)
    future.world.collision_objects = [o for o in scene.world.collision_objects if o.id != attachment.object.id]
    endpoint = report['arm_stages'][-1]
    future.robot_state = node.pick_end_state(scene.robot_state, route[endpoint])
    for i in (1, 2):
        name = f'{node.side}_gripper_joint{i}'
        future.robot_state.joint_state.position[future.robot_state.joint_state.name.index(name)] = float(closed)
    replace_payload(future.robot_state, [attachment])
    future.allowed_collision_matrix = copy.deepcopy(specimen.allowed_collision_matrix)
    prepared = run_weigh_transfer(node, dict(job), scene_override=future, plan_only=True)
    if not hasattr(node, 'prepared_continuations'):
        node.prepared_continuations = {}
    node.prepared_continuations[continuation_key(job)] = prepared
    node.log('MTC_CONTINUATION_PREPLANNED', side=node.side, node_id=job['node_id'], start_endpoint=endpoint)


def execute_route(node, job, view, specimen, target, closed, paths, report=None):
    checked_at = 0.

    def check():
        nonlocal checked_at
        state, joints = node.pick_check()
        if node.side in state.get('released_sides', ()):
            raise RuntimeError(f'{node.side} torque is released')
        if time.monotonic() - checked_at >= .2:
            view.require_current_surface()
            checked_at = time.monotonic()
        return state, joints

    def move(stage, *, settle=False):
        set_phase(node, stage.upper(), f'{node.side}: {stage} on MTC printer route')
        move_with_lease(node, paths[stage], check=check, settle=settle)

    view.require_current_surface()
    if not node.pick_service(node.pick_apply, ApplyPlanningScene.Request(scene=specimen)).success:
        raise RuntimeError('MoveIt rejected the observed specimen')
    node.pick_cad_object = copy.deepcopy(node.pick_object) if job.get('vision_backend') == 'yolo_foundationpose' else None
    move('pregrasp')
    move('grasp', settle=True)
    set_phase(node, 'CLOSE', 'Confirm contact with the specimen')
    if not node.pick_gripper(False):
        raise RuntimeError('Gripper did not confirm specimen contact')
    check()
    held_start = read_robot_state(node)
    held_start = node.pick_live_start(held_start)
    actual_attachment = node.place_attachment(
        fk(node.model, dict(zip(held_start.joint_state.name, held_start.joint_state.position)))[node.side + '_tcp'])
    node.pick_attach_object(attachment=actual_attachment)
    job.update(attachment_id=actual_attachment.object.id, held=True)
    held_stages = [name for name in ('lift','exit','observation','home') if name in paths]
    continuous = (report or {}).get('_continuous_paths', {}).get('lift')
    held_paths = continuous['validation_paths'] if continuous else [paths[name] for name in held_stages]
    plan_segments(view, 'validate_transfer', held_paths=held_paths,
                  source_support=native_support(view.region))
    if continuous:
        set_phase(node, 'LIFT', f'{node.side}: {" → ".join(continuous["targets"])} on MTC printer route')
        move_with_lease(node, continuous['trajectory'], check=check, settle=held_stages[-1] == 'home')
    else:
        for stage in held_stages:
            move(stage, settle=stage == 'home')
    check()
    attachments = payload_attachments(read_robot_state(node))
    if [(a.object.id, a.link_name) for a in attachments] != [(job['attachment_id'], node.side + '_tcp')]:
        raise RuntimeError('Held specimen attachment was lost')
    job['exit_reached'] = True
    job['home_reached'] = 'home' in paths


def move_with_lease(node, path, **options):
    path.joint_trajectory.header.frame_id = 'object-scan:' + node.route_lease_token
    node.pick_run_trajectory(path, **options)


def run_printer_pick(node, job):
    from mtc_continuation import load_continuation
    printer = job['source']
    preferred = printer.removeprefix('printer_')
    sides = (preferred, 'left' if preferred == 'right' else 'right') if job['side'] == 'auto' else (job['side'],)
    physical = job['operation'] == 'run'
    scaling = rviz_planning_scaling()
    errors = []
    for side in sides:
        observing = at_view = entering = False
        observation = None
        home_pending = None
        try:
            layout = d555_layout(printer)
            view = _PrinterPlanningView(node, ROOT, printer, layout)
            body, bed_height = _printer(layout, printer)
            node.select_arm(side)
            state, joints = node.state(physical)
            node.assert_scan_empty()
            camera = fk(node.model, joints)[side + '_camera_color_optical_frame']
            try:
                _require_view(camera, body, None, bed_height=bed_height)
                already_at_view = True
            except ValueError:
                already_at_view = False
            job.update(assigned_side=side, layout_revision=view.revision, bed_revision=view.bed_revision,
                       plan_complete=False, held=False, home_reached=False)
            folder = node.run_dir / f'printer-specimen-{side}'
            capture_pending = None
            with ExitStack() as lease:
                if physical:
                    if side in state.get('released_sides', ()):
                        raise RuntimeError(f'{side} torque is released')
                    node.wait_wrist_ready()
                    node.pick_right = {name: value for name, value in joints.items()
                                       if name.startswith(node.other + '_')}
                    node.route_lease('claim')
                    lease.callback(node.finish_route_lease)
                    if state['raw'][side][6] < open_position(side) - math.radians(5):
                        node.pick_gripper(True)
                if job.get('mtc'):
                    # The preceding GUI-authored MtcTask owns this view. Never
                    # substitute an automatically selected camera target here.
                    _require_view(camera, body, None, bed_height=bed_height)
                    if physical:
                        # Already stationary at the authored observation pose.
                        # Reading the frame and preparing an empty return path
                        # are independent; neither operation commands motion.
                        _checked_layout(ROOT, printer, view.revision, view.bed_revision)
                        capture_pool = lease.enter_context(ThreadPoolExecutor(
                            max_workers=1, thread_name_prefix='printer-capture'))
                        capture_pending = capture_pool.submit(capture_frame, node, side, folder)
                    import home_motion
                    home = home_motion.joint_request(side, {f'{side}_joint{i}': 0. for i in range(1, 7)})
                    for constraint in home.goal_constraints[0].joint_constraints:
                        constraint.tolerance_above = .0001
                        constraint.tolerance_below = 0. if constraint.joint_name.endswith(('joint2', 'joint3')) else .0001
                    home.max_velocity_scaling_factor, home.max_acceleration_scaling_factor = scaling
                    def prepare_home():
                        return home_motion.plan(node, home, home_motion.home_scene(node))
                    # Continue directly from the fresh frame into inference.
                    # The independent empty-return plan must finish before any
                    # pickup execution, and is also awaited on error recovery.
                    if physical:
                        home_pending = capture_pool.submit(prepare_home)
                        home_path = None
                    else:
                        home_path = prepare_home()
                    observation = PrinterObservation(printer, side, view.revision, camera, None,
                                                     view.bed_revision, home_path)
                elif already_at_view and not physical:
                    observation = PrinterObservation(printer, side, view.revision, camera, None, view.bed_revision)
                else:
                    observation = plan_observation(node, printer, physical=physical, scaling=scaling)
                    if not physical:
                        detail = f'{side}: exterior view planned. Fresh D405 capture needed for pickup'
                        try:
                            from printer_rviz_goal import set_observation_query_goal
                            job['rviz_goal'] = set_observation_query_goal(observation.path, side, node.model, timeout=4.0)
                        except Exception as exc:
                            job['rviz_goal'] = {'confirmed': False, 'reason': str(exc)}
                            node.log('PRINTER_RVIZ_GOAL_UNCONFIRMED', side=side, reason=str(exc))
                            detail += f'. RViz goal unconfirmed: {exc}'
                        set_phase(node, 'PLANNED', detail)
                        return
                    set_phase(node, 'OBSERVE', f'{side}: move D405 to the exterior printer view')
                    observing = True
                    def check_view():
                        view.require_current_surface()
                        return node.pick_check()
                    move_with_lease(node, observation.path, check=check_view)

                at_view = True
                observing = False
                if not physical:
                    node.wait_wrist_ready()
                layout = _checked_layout(ROOT, printer, view.revision, view.bed_revision)
                set_phase(node, 'CAPTURE', f'{side} D405: capture specimen using the registered printer model')
                meta = capture_pending.result() if capture_pending is not None else capture_frame(node, side, folder)
                measurement = None
                job['bed_revision'] = view.bed_revision
                node.printer_planning_view = view
                lease.callback(setattr, node, 'printer_planning_view', None)
                continuation = load_continuation(job)
                node.prepared_continuations = {}
                specimen, target, width, paths, report = specimen_route(
                    node, observation, view, measurement, scaling, capture=(folder, meta), physical=physical,
                    vision_backend=job.get('vision_backend', 'graspnet'), mtc=job.get('mtc'),
                    continuation=continuation if continuation is None or continuation['side'] == side else None)
                if home_pending is not None:
                    observation = replace(observation, home_path=home_pending.result())
                job.update(plan_complete=True, mtc_graph=report['mtc_graph'])
                if physical:
                    entering = True
                    node.grasp_goal_side = side
                    execute_route(node, job, view, specimen, target, width, paths, report)
                    endpoint = 'home' if job['home_reached'] else 'printer exit'
                    set_phase(node, 'DONE', f'{side}: {endpoint} with the specimen from {printer}')
                else:
                    set_phase(node, 'PLANNED', f'{side}: saved printer pickup route and connected placement planned')
                return
        except (RuntimeError, ValueError, OSError) as exc:
            node.log('MTC_PRINTER_ARM_REJECTED', printer=printer, side=side, reason=str(exc))
            if observing or entering or node.moving or node.route_cleanup_token or (at_view and node.stop_event.is_set()):
                node.recovery_required = True
                raise
            if node.stop_event.is_set():
                raise
            if at_view and physical:
                try:
                    if home_pending is not None:
                        observation = replace(observation, home_path=home_pending.result())
                    set_phase(node, 'RETURN_HOME', f'{side}: return on the preplanned exterior path')
                    _checked_layout(ROOT, printer, observation.layout_revision)
                    with ExitStack() as home_lease:
                        node.route_lease('claim')
                        home_lease.callback(node.finish_route_lease)
                        move_with_lease(node, observation.home_path)
                    _, joints = node.state(True)
                    if max(abs(joints[f'{side}_joint{i}']) for i in range(1, 7)) > math.radians(3):
                        raise RuntimeError('Exterior return did not reach home')
                except Exception as home_error:
                    node.recovery_required = True
                    raise RuntimeError(f'{exc}; empty home return failed: {home_error}') from home_error
            errors.append(f'{side}: {exc}')
    raise RuntimeError('Printer pickup unavailable: ' + '; '.join(errors))
