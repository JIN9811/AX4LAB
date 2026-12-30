"""Measured D405 pickup to a held endpoint through the existing MTC worker."""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
import copy
import json
import math
import time

from moveit_msgs.srv import ApplyPlanningScene
import numpy as np

from grasp_mtc_bridge import _pose
from mtc_empty_return import record_empty_home, require_empty_return
from grasp_pick import PickMixin
from grasp_place import PlaceMixin
from grasp_candidate_display import select_planned_grasp
from grasp_pick import copy_robot_state, platen_jaw_extent, read_robot_state
from rebot_vr_mock.specimen_verification import VerificationStopped
from grasp_search_surfaces import BED_ZERO_MM
from graspnet_mtc_pick import plan_segments
from specimen_face_grasp import PRINTER_PREFERRED_BITE_M, specimen_face_choices
from held_route_bridge import environment_snapshot
from moveit_motion import rviz_planning_scaling
from mtc_transfer import confirm_start, native_support, set_phase
from printer_graspnet import prepare, register_observation
from printer_wrist_bed import (ROOT, PrinterObservation, _checked_layout, _printer,
                              _PrinterPlanningView, _require_view, plan_observation)
from rebot_vr_mock.foundation_grasp import load_result
from rebot_vr_mock.grasp_geometry import fk, grasp_targets
from rebot_vr_mock.gripper_assets import payload_attachments, replace_payload
from rebot_vr_mock.gripper_coordinates import model_finger_position, motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.planning_execution import validate_start
from specimen_observation import capture_frame

ARM_STAGES = ('pregrasp', 'grasp', 'lift', 'exit', 'home')
OBSERVATION_STAGES = (*ARM_STAGES[:-1], 'observation')


class PlatenContactDoesNotFit(RuntimeError):
    """Only this planned contact misses the specimen with the jaws open."""


class PlatenOverlap(RuntimeError):
    """An additional return overlaps the static payload before route planning."""


class PlatenEdgeUncertain(RuntimeError):
    """A low, irregular edge near the part may also obstruct the next release."""


class PlatenContactUncertain(RuntimeError):
    """The current image could not support either contact source."""


def d555_layout(printer):
    layout = _checked_layout(ROOT, printer)
    entity = next(e for e in layout['entities'] if e['id'] == printer)
    if not str(entity.get('source', '')).lower().startswith('d555'):
        raise RuntimeError(f'{printer}: apply its D555 registration before planning an exterior view')
    return layout


def refresh_printer_frame(node, side, folder, meta, view, layout, printer):
    """Re-expose a noisy entrance at the same view, before any inference or pickup."""
    from printer_contact_frame import record_frame

    def selected():
        if meta.get('side') == side:
            frame = record_frame(ROOT, layout, printer, meta, entrance, capture=folder)
            return dict(meta, printer_frame=frame)
        return meta

    # The D405 stream timestamps the RGB + depth pair at receipt. Legacy
    # observations without a stream timestamp still follow their original path.
    if 'frame_received_time' not in meta:
        return meta
    initial = meta['joints']
    attempts = []
    for index in range(3):
        confirm_start(node, meta, initial, physical=True)
        registered, _, _ = register_observation(folder, layout, None, printer)
        entrance = registered['entrance_registration']
        noisy = entrance.get('edge_spread_m', 0.) > .005
        if not noisy and not attempts:
            return selected()
        attempts.append(dict(frame_received_time=meta['frame_received_time'],
                             entrance=entrance, attempt=index+1))
        report = folder.with_name(folder.name + '-captures.json')
        report.write_text(json.dumps(attempts, indent=2, allow_nan=False))
        if not noisy or index == 2:
            return selected()
        view.require_current_surface()
        confirm_start(node, meta, initial, physical=True)
        # Retain rejected RGB, depth and transforms. Keep the current frame at
        # the canonical path for the planner, evidence reader and live preview.
        folder.rename(folder.with_name(f'{folder.name}-rejected-{index+1}'))
        fresh = capture_frame(node, side, folder)
        if not (fresh['serial'] == meta['serial'] and fresh['frame_received_time'] > meta['frame_received_time']):
            raise ValueError('D405 recapture did not provide a newer frame from the same wrist')
        meta = fresh
    return meta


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
    argv = [str(node.a.runtime / 'venv/bin/python'), str(ROOT / 'tools/graspnet_infer.py'),
                     '--runtime', str(node.a.runtime), '--capture', str(folder),
                     '--target-mask', str(folder / 'target-mask.npy'), '--yaw-samples', '12',
                     '--sample-tilts']
    node.subprocess(argv, 90)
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
    return graspnet_choices(node, region, reference, specimen, detection['depth_points'], fixed_placement)


def graspnet_choices(node, region, reference, specimen, depth_points, fixed_placement=False):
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
    if callable(getattr(type(node), 'pick_candidate_batch', None)):
        def batch(targets):
            nonlocal queries
            queries += len(targets)
            return node.pick_candidate_batch(targets, ik_reference)
        reachable.batch = batch
    platen_points = platen_contacts = None
    if region.surface == 'utm_platen':
        xyz, _, mask = node.fused
        platen_points = xyz[mask]
        platen_contacts = node.capture_frames[0].get('platen_contacts')
    choices, targets = specimen_face_choices(node.specimen_world,
        np.asarray(node.pick_object.primitives[0].dimensions), region, opened, candidates=node.candidates, side=node.side,
        fixed_placement=fixed_placement, reachable=reachable, platen_points=platen_points,
        platen_contacts=platen_contacts)
    if platen_points is not None and choices and 'closed_finger' in choices[0]:
        # One envelope for planning, attachment and both return paths. Only
        # change its XY basis, never discard points or change the platen Z.
        contact = targets[choices[0]['index']][1]
        def level_envelope(box, dims, floor):
            jaw = contact[:3, 1]
            normal = np.array([0., 0., 1.])
            basis = np.column_stack((np.cross(jaw, normal), jaw, normal))
            local = platen_points @ basis
            lo, hi = local.min(axis=0) - .001, local.max(axis=0) + .001
            lo[2] = floor
            hi[2] = max(hi[2], floor + dims[2])
            if np.any(hi - lo > .15):
                raise ValueError('Measured platen envelope too large')
            frame = np.eye(4)
            frame[:3, :3] = basis
            frame[:3, 3] = basis @ ((lo + hi) / 2)
            return frame, hi - lo
        specimen = node.pick_world_object(apply=False, measured_fingers_only=True,
                                          specimen_geometry=level_envelope)
    node.log('MTC_PRINTER_IK_SCREENED', seconds=time.monotonic()-screened_at,
             queries=queries, candidates=len(choices))
    return specimen, choices, targets, depth_points


def platen_observation(node, folder, region, reference):
    # Use the registered circular platen ROI and the existing fused RGB-D path.
    node.capture_frames = []
    node.add_capture(folder, 0)
    node.infer_fused(yaw_samples=12, sample_tilts=True, apply_scene=False)
    if not node.candidates:
        raise RuntimeError('No GraspNet candidate on the UTM platen')
    specimen = node.pick_world_object(apply=False, measured_fingers_only=True)
    return graspnet_choices(node, region, reference, specimen, int(node.fused[2].sum()))


def reset_platen_observation(node, folder, region, reference):
    """Use the disposal task's D405 / GraspNet path before the setdown hint."""
    from utm_setdown import coordinate_pick
    try:
        result = platen_observation(node, folder, region, reference)
    except (ValueError, RuntimeError) as error:
        if str(error) not in ('Multiple bodies have GraspNet contacts',
                              'No GraspNet candidate on the UTM platen',
                              'GraspNet contact not supported by specimen',
                              'No unambiguous GraspNet contact on the platen specimen'):
            raise
        fallback = coordinate_pick(node, region, str(error))
        if fallback is None:
            # Contact assignment can fail before a single component is
            # selected. There is no usable obstacle list at this boundary.
            raise PlatenContactUncertain(str(error)) from error
        return fallback
    from utm_setdown import release_choices
    specimen, choices, targets, depth_points = result
    reverse, poses = release_choices(node, region, observation=node.specimen_world,
                                     start=max(targets, default=-1) + 1)
    if reverse:
        targets.update(poses)
        node.log('UTM_RELEASE_APPROACH', tcp_m=poses[reverse[0]['index']][1][:3,3].tolist(),
                 alternatives=len(choices))
    return specimen, reverse + choices, targets, depth_points


def platen_lift(box, dimensions, bounds):
    """Choose the vertical leg before withdrawing toward the base."""
    from grasp_pick import platen_lift_clear
    rise = .005
    if platen_lift_clear(box, dimensions, bounds, rise=rise + .005):
        return rise
    if not platen_lift_clear(box, dimensions, bounds, rise=0.):
        raise PlatenOverlap('Platen obstacle overlaps the specimen before lift')
    raise RuntimeError('Insufficient clearance above the specimen for platen withdrawal')


def platen_exit(region):
    # Same 110 mm withdrawal towards the base as check_platen_return.
    center = np.array([region.x, region.y, region.z])
    distance = np.linalg.norm(center[:2])
    if not np.isfinite(distance) or distance <= .11:
        raise ValueError('No room for platen withdrawal toward base')
    outward = np.r_[-center[:2] / distance, 0.]
    return outward, center + .11 * outward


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
    if getattr(getattr(node, 'pick_planner', None), 'connected_route', False) is True:
        # Order by jaw alignment in the measured specimen frame. Preserve
        # every distance and roll alternative as a fallback.
        from specimen_face_grasp import grasp_alignment_cost
        def preference(choice):
            _, tcp, _, gap = targets[choice['index']]
            cost = grasp_alignment_cost(tcp, node.specimen_world)
            offset = abs(float((tcp[:3, 3] - world[:3, 3]) @ tcp[:3, 0]))
            return (round(cost, 5), -gap, abs(offset - PRINTER_PREFERRED_BITE_M) > .0001)
        retained.sort(key=preference)
    return retained


def _printer_bite_groups(candidates, targets, box, *, reorient=False):
    """Race the shallow contacts first, preserving indices and order in each queue."""
    preferred, remaining = [], []
    for choice in candidates:
        tcp = targets[choice['index']][1]
        # Insertion is along the inclined TCP axis, not along world X.
        bite = float((tcp[:3, 3] - box[:3, 3]) @ tcp[:3, 0])
        if math.isclose(bite, PRINTER_PREFERRED_BITE_M, abs_tol=1e-6):
            preferred.append(choice)
        else:
            remaining.append(choice)
    if reorient:
        # A diagonal initial grasp can square itself up between the fingers,
        # invalidating the otherwise correct, preplanned table regrasp.
        # Race the face-aligned contacts first. Keep all other candidates.
        aligned, oblique = [], []
        for choice in preferred + remaining:
            jaw = targets[choice['index']][1][:3, 1]
            face = np.max(np.abs(box[:3, :2].T @ jaw))
            (aligned if face >= math.cos(math.radians(5)) else oblique).append(choice)
        if aligned and oblique:
            return aligned, oblique
    return (preferred, remaining) if preferred else (remaining, [])


class _ContinuationView:
    """Per-candidate release geometry and telemetry, isolated from the live job."""
    pick_open_state = PickMixin.pick_open_state
    released_scene = PlaceMixin.released_scene

    def __init__(self, node, lane):
        self.node = node
        self.pick_planner = lane
        self.prepared_continuations = {}
        self.events = []

    def __getattr__(self, name):
        return getattr(self.node, name)

    def publish(self):
        # The owner remains in PLANNING until a complete route wins.
        pass

    def log(self, event, **fields):
        self.events.append((event, fields))


def _display_paths(paths, report):
    """Use the same blended trajectories as execution, once per group."""
    joined = report.get('_continuous_paths', {})
    consumed = set()
    for name, path in zip(report['arm_stages'], paths, strict=True):
        if name in consumed:
            continue
        if name in joined:
            consumed.update(joined[name]['targets'])
            path = joined[name]['trajectory']
        yield path


def _publish_connected(node, scene, paths, report, continuation):
    from mtc_continuation import continuation_key
    from moveit_msgs.msg import DisplayTrajectory
    prepared = getattr(node, 'prepared_continuations', {}).get(continuation_key(continuation))
    if prepared is None:
        return
    _, placement, transfer = prepared['solution']
    trajectory = [*_display_paths(paths, report), *_display_paths(placement, transfer)]
    node.paths.publish(DisplayTrajectory(model_id=scene.robot_model_name,
                       trajectory_start=scene.robot_state, trajectory=trajectory))


def _connected_solver(node, job, specimen, scene, candidates, allowed, physical, results, *, return_home=None):
    from moveit_msgs.msg import RobotTrajectory
    from rclpy.serialization import deserialize_message
    widths = {choice['index']: choice['closed_finger'] for choice in candidates}

    def prepare(lane):
        report = json.loads((lane.folder / 'result.json').read_text())
        index = report['index']
        stages = report['arm_stages']
        if (physical and tuple(stages) not in allowed) or not isinstance(report.get('mtc_graph'), dict):
            raise RuntimeError('Incomplete connected MTC pickup')
        paths = [deserialize_message((lane.folder / f'segment-{i}.cdr').read_bytes(), RobotTrajectory)
                 for i in range(report['segments'])]
        from graspnet_mtc_pick import apply_pick_preview, load_continuous_paths
        # Match the exact parent world, including non-payload depth returns.
        preview = copy.copy(scene)
        preview.world = copy.copy(scene.world)
        apply_pick_preview(preview, specimen)
        objects = tuple(preview.world.collision_objects)
        lane.paired_return = getattr(getattr(node, 'pick_planner', None), 'paired_return', False) is True
        if return_home is not None and not any(
                obj.id in ('qm100t_fixed', 'qm100t_crosshead') for obj in specimen.world.collision_objects):
            lane.checked_region = node.region
        lane.retreat_world = (preview.world.octomap, objects)
        lane.world = (preview.world.octomap, tuple(
            obj for obj in objects if obj.id != 'grasp_search_specimen'))
        view = _ContinuationView(node, lane)
        try:
            if return_home is not None:
                load_continuous_paths(lane.folder, report)
                route = dict(zip(stages, paths, strict=True))
                prepare_platen_return(view, specimen, widths[index], route, report, return_home(), scene=scene)
                view.checked_return = {key: report[key] for key in ('_platen_retreat', '_platen_attachment')}
            else:
                prepare_continuation(view, job, specimen, scene, paths, report, widths[index])
        except RuntimeError as error:
            if str(error).startswith('MTC planning failed:'):
                event = 'PLATEN_RETURN_REJECTED' if return_home is not None else 'MTC_GRASP_PLACEMENT_REJECTED'
                node.log(event, candidate=index, reason=str(error))
            raise
        results[index] = view
    return prepare


class _ContactPlanningView:
    """Cancel only the speculative route if its parallel contact task fails."""
    def __init__(self, view, stop, contact):
        self.view = view
        self.stop_event = SimpleNamespace(is_set=lambda: stop.is_set() or (
            contact.done() and (contact.cancelled() or contact.exception() is not None)))

    def __getattr__(self, name):
        return getattr(self.view, name)


def _pickup_segments(view, stop, contact, **goals):
    if contact is None:
        return plan_segments(view, 'printer_pick_home', **goals)
    if contact.done():
        contact.result()
    try:
        return plan_segments(_ContactPlanningView(view, stop, contact), 'printer_pick_home', **goals)
    finally:
        # The worker reports cancellation. Preserve the actual contact failure
        # for recovery and never mark the shared job stop event.
        if contact.done():
            contact.result()


class HomeDeparture:
    """Share one planned HOME endpoint between empty motion and the pickup solver."""
    sent = False
    reached = False

    def start(self, pool, node, view, observation, physical, scene_pending, home_pending):
        def path():
            return home_pending.result() if home_pending is not None else observation.home_path

        def snapshot():
            scene = copy.copy(scene_pending.result() if scene_pending is not None else node.route_scene())
            state = copy_robot_state(scene.robot_state)
            if physical:
                state = node.pick_live_start(state)
            # Use the actual trajectory endpoint, including the solver's joint tolerances.
            scene.robot_state = PickMixin.pick_end_state(state, path())
            return scene

        def depart():
            frozen.result()
            if not physical:
                return
            refresh = getattr(node, 'refresh_view_lease', None)
            if refresh is not None:
                refresh()
            view.require_current_surface()
            node.assert_scan_empty()
            node.pick_check()
            node.log('MTC_PICK_HOME_START', side=node.side)
            self.sent = True
            move_with_lease(node, path())
            self.reached = True
            node.log('MTC_PICK_HOME_REACHED', side=node.side)

        frozen = pool.submit(snapshot)
        return frozen, pool.submit(depart)


def specimen_route(node, observation, view, measurement, scaling, *, during=None, **options):
    with ExitStack() as work:
        overlap = during or options.get('departure')
        pool = work.enter_context(ThreadPoolExecutor(max_workers=2, thread_name_prefix='pick-overlap')) if overlap else None
        def solve(*, check_edge=False):
            return _solve_specimen_route(node, observation, view, measurement, scaling,
                                         during=during, pool=pool, check_edge=check_edge, **options)

        try:
            return solve(check_edge=not overlap)
        except (PlatenOverlap, PlatenEdgeUncertain, PlatenContactUncertain) as error:
            from platen_rgbd import uncertain_edge
            # Only a stationary, empty UTM reset can re-observe. Keep all
            # collision checks. The new snapshot must solve from scratch.
            next_task = options.get('continuation') or {}
            if (overlap or not options.get('physical') or view is not node
                    or view.region.surface != 'utm_platen'
                    or options.get('vision_backend', 'graspnet') != 'graspnet'
                    or next_task.get('mtc', {}).get('grasp_profile') != 'held_place'
                    or (isinstance(error, PlatenOverlap)
                        and not uncertain_edge(getattr(node, 'platen_obstacles', ()), view.region.z))):
                raise
            folder, original = options['capture']
            view.require_current_surface()
            node.assert_scan_empty()
            node.pick_check()
            node.log('PLATEN_REOBSERVE', side=node.side,
                     reason='ambiguous_contact' if isinstance(error, PlatenContactUncertain) else 'ambiguous_depth_edge')
            set_phase(node, 'CAPTURE', f'{node.side} D405: recheck platen at the same pose')
            retry = folder.with_name(folder.name + '-recheck')
            meta = capture_frame(node, node.side, retry)
            confirm_start(node, meta, original['joints'], physical=True)
            options['capture'] = (retry, meta)
            # Do not reuse the first scene or an already running route.
            options.pop('scene_pending', None)
            return solve()


def _solve_specimen_route(node, observation, view, measurement, scaling, *, capture, physical, during, pool,
                          vision_backend='graspnet', mtc=None, continuation=None, home_pending=None,
                          held_goal=None, scene_pending=None, departure=None, check_edge=False):
    platen = view is node and view.region.surface == 'utm_platen'
    printer = view.region.surface if platen else observation.printer
    if not platen:
        layout = _checked_layout(ROOT, printer, view.revision, view.bed_revision)
    folder, meta = capture
    reference = meta['joints']
    capture_checked = time.time()
    captured_start = confirm_start(node, meta, reference, physical=physical)
    if vision_backend == 'yolo_foundationpose':
        infer = foundation_observation
    elif vision_backend == 'graspnet':
        infer = graspnet_observation
    else:
        raise ValueError(f'Unsupported printer vision backend: {vision_backend}')
    node.candidates, node.specimen_model, node.candidate_backend = [], None, None
    parallel_move = None
    if during:
        from mtc_contact import parallel_contact
        scene_pending, parallel_move = parallel_contact(pool, node, during, physical, layout, scene_pending,
                                                       home_pending, capture=meta.get('printer_frame'))
    elif departure:
        scene_pending, parallel_move = departure.start(pool, node, view, observation, physical,
                                                      scene_pending, home_pending)
    # Overlap perception with the scene fetch for every pickup surface.
    # Live start and the pre-execution world comparison remain authoritative.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='pickup-scene') as scene_pool:
        snapshot = scene_pending
        if snapshot is None and getattr(node, 'pick_planner', None) is not None:
            snapshot = scene_pool.submit(node.route_scene)
        if platen:
            reset = (physical and vision_backend == 'graspnet' and continuation is not None
                     and continuation.get('mtc', {}).get('grasp_profile') == 'held_place')
            observe = reset_platen_observation if reset else platen_observation
            specimen, choices, targets, depth_points = observe(node, folder, view.region, reference)
            if reset and check_edge:
                # The pickup can clear an edge that will obstruct opening
                # the other hand on the next cycle. Recheck while stationary,
                # before committing the observation to the shared scene.
                from platen_rgbd import uncertain_edge
                if uncertain_edge(getattr(node, 'platen_obstacles', ()), view.region.z):
                    raise PlatenEdgeUncertain('Ambiguous return near the platen release')
        else:
            specimen, choices, targets, depth_points = infer(node, folder, view.region, layout, measurement, printer, reference)
        scene = snapshot.result() if snapshot is not None else None
    if parallel_move is not None and parallel_move.done():
        parallel_move.result()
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
    if not platen and any(e.get('id') == printer and e.get('asset') == 'printer'
                          for e in layout.get('entities', ())):
        from printer_clearance import guide_clearances
        clearance = guide_clearances([targets[c['index']][1] for c in candidates], view.region)
        candidates = [c for c, gap in zip(candidates, clearance) if gap >= 0.]
        node.log('PRINTER_GUIDE_CLEARANCE', surface=printer, considered=len(clearance), kept=len(candidates),
                 best_mm=float(clearance.max()*1000))
        if not candidates:
            raise RuntimeError('No grasp clears the printer guides during withdrawal')
    if continuation is not None and continuation.get('mtc', {}).get('grasp_profile') == 'weigh_transfer':
        if 'table_regrasp' in continuation['mtc']:
            # The old screen assumes a single grasp and +Z at the platen.
            # Bind the actual observed bed frame to the connected solve instead.
            continuation = dict(continuation, printer_yaw_rad=float(view.region.yaw))
        else:
            candidates = placement_candidates(node, candidates, targets)
    needs_observation = mtc is not None and any(stage.get('target') == 'observation'
        for branch in mtc['branches'] for stage in branch['stages'])
    observation_joints = ({f'{node.side}_joint{i}': float(reference[f'{node.side}_joint{i}']) for i in range(1,7)}
                          if needs_observation else {})

    lift_options = {}
    if platen:
        outward, outside = platen_exit(view.region)
        if held_goal is not None:
            lift_options['held_goal'] = held_goal
        lift_options['platen_lift_m'] = platen_lift(node.specimen_world, dimensions, node.platen_bounds)
        node.log('PLATEN_LIFT_PLAN', rise_m=lift_options['platen_lift_m'], clearance_m=.005)
    else:
        body, _ = _printer(layout, printer)
        outward = -body[:3, 1].copy()
        outward[2] = 0.
        outward /= np.linalg.norm(outward)
        from printer_clearance import OUTSIDE_Y
        outside = (body @ [0., OUTSIDE_Y, 0., 1.])[:3]
    planning_started_at = capture_checked if parallel_move is not None else time.time()
    start = captured_start if parallel_move is not None else confirm_start(node, meta, reference, physical=physical)
    if scene is None:
        scene = node.route_scene()
    environment = environment_snapshot(scene)
    if physical and parallel_move is None:
        scene.robot_state = node.pick_live_start(scene.robot_state)
    velocity, acceleration = scaling
    detail = 'plan platen pickup and held return' if platen else 'solve the saved pickup route and connected placement'
    set_phase(node, 'PLANNING', f'{node.side}: {detail}')
    allowed = (((*ARM_STAGES, 'held_pose'),) if held_goal is not None else
               (ARM_STAGES, ARM_STAGES[:-1], OBSERVATION_STAGES, (*OBSERVATION_STAGES,'home')))
    results = {}
    on_pick = None
    planner = getattr(view, 'pick_planner', None)
    if (mtc or {}).get('strategy', 'fallbacks') == 'fallbacks':
        if (platen and continuation is None and getattr(planner, 'connected_return', False) is True):
            # A winner must include checked empty and loaded returns. The same
            # background empty HOME plan is shared read-only by all contenders.
            def empty_home():
                return home_pending.result() if home_pending is not None else observation.home_path
            lift_options['connected_return'] = True
            on_pick = _connected_solver(node, None, specimen, scene, candidates, allowed, physical, results,
                                        return_home=empty_home)
        elif (continuation is not None and continuation.get('mtc', {}).get('grasp_profile') == 'weigh_transfer'
              and getattr(planner, 'connected_route', False) is True):
            on_pick = _connected_solver(node, continuation, specimen, scene, candidates, allowed, physical, results)
    # A sorted mixed queue still lets a faster deep grasp cancel every shallow
    # route. Keep the same D405 frame, scene and connected solver for both waves.
    fallback = []
    if platen and reset:
        # In automatic collection this sample was just placed, not crushed.
        # Try the release height on the recognized part before the low TR
        # contacts. Preserve all the original contacts as a second wave.
        reverse = [c for c in candidates if targets[c['index']][0] == -1]
        if reverse:
            fallback = [c for c in candidates if targets[c['index']][0] != -1]
            candidates = reverse
    if not platen and vision_backend == 'graspnet' and (mtc or {}).get('strategy', 'fallbacks') == 'fallbacks':
        candidates, fallback = _printer_bite_groups(
            candidates, targets, node.specimen_world,
            reorient='table_regrasp' in (continuation or {}).get('mtc', {}))
    while candidates:
        if node.stop_event.is_set():
            raise InterruptedError('MTC planning canceled')
        try:
            winner, paths, report = _pickup_segments(
                view, node.stop_event, parallel_move, preview_object=specimen, candidates=candidates, scene_override=scene,
                on_pick=on_pick, publish_path=not physical and continuation is None,
                measured_start=None if physical or departure else start, source_support=native_support(view.region),
                printer_exit_direction=outward.tolist(), printer_exit_plane_m=float(outside @ outward),
                observation_joints=observation_joints, **lift_options,
                joint_velocity_scale=velocity, joint_acceleration_scale=acceleration,
                cartesian_velocity_scale=velocity, cartesian_acceleration_scale=acceleration,
                **({'mtc': mtc} if mtc is not None else {}))
        except RuntimeError as error:
            if not fallback or not str(error).startswith('MTC planning failed:'):
                raise
            candidates, fallback = fallback, []
            continue
        if ((physical or held_goal is not None) and tuple(report.get('arm_stages', ())) not in allowed) or not isinstance(report.get('mtc_graph'), dict):
            raise RuntimeError(f'MTC returned an incomplete pickup from {printer}')
        route = dict(zip(report['arm_stages'], paths, strict=True))
        closed = next(choice['closed_finger'] for choice in candidates if choice['index'] == winner)
        try:
            if platen and not lift_options.get('connected_return'):
                home = home_pending.result() if home_pending is not None else observation.home_path
                prepare_platen_return(node, specimen, closed, route, report, home, scene=scene)
            if continuation is not None and on_pick is None:
                prepare_continuation(node, continuation, specimen, scene, paths, report, closed)
            break
        except RuntimeError as error:
            prefix = 'MTC planning failed:'
            if platen and continuation is None:
                prefix += ' Collision on final '
            # This is still the planning loop, before any approach command.
            # A missed contact invalidates one pose, not the entire capture.
            if not (platen and isinstance(error, PlatenContactDoesNotFit)) and not str(error).startswith(prefix):
                raise
            node.log('PLATEN_RETURN_REJECTED' if platen else 'MTC_GRASP_PLACEMENT_REJECTED',
                     candidate=winner, reason=str(error))
            # A shorter approach to the same contact cannot repair the loaded route.
            rejected = targets[winner][1]
            candidates = [choice for choice in candidates
                          if not np.allclose(targets[choice['index']][1], rejected, atol=1e-6, rtol=0)]
            if not candidates and fallback:
                candidates, fallback = fallback, []
            if not candidates:
                if platen:
                    raise
                raise RuntimeError('MTC planning failed: no grasp completes the connected placement') from error
    if parallel_move is not None:
        node.log('MTC_PICK_ROUTE_READY', side=node.side,
                 **({'home_finished': parallel_move.done()} if departure else {'contact_finished': parallel_move.done()}))
        parallel_move.result()
    return_target = None
    if parallel_move is not None and physical:
        frozen = scene.robot_state.joint_state
        return_target = dict(zip(frozen.name, frozen.position))
    confirm_start(node, meta, reference, physical=physical, planning_started_at=planning_started_at,
                  contact_return=return_target, **({'home_return': True} if departure else {}))
    if environment_snapshot(node.route_scene()) != environment:
        raise RuntimeError(f'Workcell collision geometry changed while solving pickup from {printer}')
    candidate, target, _, _ = targets[winner]
    if on_pick is not None:
        if winner not in results or not report.get('candidate_planning', {}).get('connected_routes'):
            raise RuntimeError('Native worker returned a pickup without its connected route')
        selected = results[winner]
        if lift_options.get('connected_return'):
            report.update(selected.checked_return)
        else:
            node.prepared_continuations = selected.prepared_continuations
        for event, fields in selected.events:
            node.log(event, **fields)
    if physical and not platen:
        # FK only needs joint names/coordinates. The retained arm targets and
        # measured fingers will be refreshed at contact, before attaching.
        from moveit_msgs.msg import RobotState
        report['_contact_seed'] = RobotState(joint_state=copy.deepcopy(scene.robot_state.joint_state))
    if continuation is not None and not physical:
        _publish_connected(node, scene, paths, report, continuation)
    select_planned_grasp(node, candidate, target, width=2 * closed)
    node.log('MTC_PRINTER_PICK_PLANNED', side=node.side, printer=printer, candidate=winner,
             points=depth_points, vision_backend=vision_backend, stages=report['arm_stages'],
             grasp_tcp=target.tolist(), tcp_specimen=(np.linalg.inv(target) @ node.specimen_world).tolist(),
             face_error_deg=float(np.degrees(np.arccos(np.clip(
                 np.max(np.abs(box_rotation[:, :2].T @ target[:3, 1])), 0., 1.)))),
             jaw_level_deg=math.degrees(math.asin(float(np.clip(abs(target[2,1]),0.,1.)))),
             continuation_preplanned=continuation is not None)
    return specimen, target, closed, route, report


def prepare_continuation(node, job, specimen, scene, paths, report, closed):
    """Use the table's held-transform placement solve before touching the object."""
    from mtc_continuation import continuation_key
    from mtc_weigh_transfer import run_weigh_transfer
    route = dict(zip(report['arm_stages'], paths, strict=True))
    grasp_state = node.pick_end_state(scene.robot_state, route['grasp'])
    q = dict(zip(grasp_state.joint_state.name, grasp_state.joint_state.position))
    attachment = report.get('_platen_attachment')
    if attachment is None:
        attachment = node.place_attachment(fk(node.model, q)[node.side + '_tcp'])
    future = copy.copy(scene)
    future.world = copy.copy(scene.world)
    # The observed platen diff may also add or remove stationary D405
    # returns. Carry those through the held HOME boundary, just as in the
    # checked lift. Only the specimen moves with the gripper.
    if specimen.world.collision_objects:
        from graspnet_mtc_pick import apply_pick_preview
        apply_pick_preview(future, specimen)
    future.world.collision_objects = [o for o in future.world.collision_objects if o.id != attachment.object.id]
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


def reverse_approach(path):
    """Time-reverse the arm-only path, without re-solving IK or retiming."""
    result = copy.deepcopy(path)
    points = result.joint_trajectory.points
    stamps = [p.time_from_start.sec * 10**9 + p.time_from_start.nanosec for p in points]
    if (len(points) < 2 or stamps[0] < 0 or any(a >= b for a,b in zip(stamps, stamps[1:]))
            or any(p.effort for p in points) or result.multi_dof_joint_trajectory.points):
        raise RuntimeError('Invalid platen approach for empty retreat')
    for point, stamp in zip(points, stamps):
        point.time_from_start.sec, point.time_from_start.nanosec = divmod(stamps[-1]-stamp, 10**9)
        point.velocities = [-v for v in point.velocities]
    points.reverse()
    return result


def prepare_platen_return(node, specimen, closed, paths, report, home, *, scene=None):
    """Validate both outcomes on the original capture, before leaving the view."""
    from graspnet_mtc_pick import apply_pick_preview
    if home is None or tuple(paths) not in (ARM_STAGES, (*ARM_STAGES,'held_pose')):
        raise RuntimeError('Missing preplanned UTM pickup or empty HOME')
    continuous = report.get('_continuous_paths', {}).get('lift')
    if (continuous is not None or 'held_pose' in paths) and tuple((continuous or {}).get('targets', ())) != tuple(paths)[2:]:
        raise RuntimeError('UTM continuous return is incomplete')
    if scene is None:
        scene = node.route_scene()
    if payload_attachments(scene.robot_state):
        raise RuntimeError('Expected empty gripper before platen pickup')
    future = copy.copy(scene)
    future.world = copy.copy(scene.world)
    apply_pick_preview(future, specimen)
    future.robot_state = node.pick_end_state(scene.robot_state, paths['grasp'])
    js = future.robot_state.joint_state
    fingers = [js.name.index(f'{node.side}_gripper_joint{i}') for i in (1, 2)]
    opened = model_finger_position(node.side, motor_to_finger(node.side, open_position(node.side)))
    for i in fingers:
        js.position[i] = opened
    tcp = fk(node.model, dict(zip(js.name, js.position)))[node.side + '_tcp']
    if not platen_jaw_extent(node, tcp) < opened:
        raise PlatenContactDoesNotFit('MTC planning failed: Specimen falls outside open jaw width')
    retreat = (reverse_approach(paths['grasp']), reverse_approach(paths['pregrasp']), home)
    for first, second in zip(retreat, retreat[1:]):
        a, b = first.joint_trajectory, second.joint_trajectory
        validate_start(b.joint_names, b.points[0].positions, dict(zip(a.joint_names, a.points[-1].positions)))
    # Only a connected candidate owns a pair of shared scene snapshots.
    # The resident planner advertises the protocol but has no candidate world.
    from connected_pick import ContinuationLane
    lane = getattr(node, 'pick_planner', None)
    paired = (isinstance(lane, ContinuationLane) and getattr(lane, 'paired_return', False) is True
              and getattr(lane, 'platen_sweeps', False) is True
              and lane.same_world(future, retreat=True))
    opened_scene = copy.copy(future)
    opened_scene.world = copy.copy(future.world)
    opened_scene.robot_state = copy_robot_state(future.robot_state)

    for i in fingers:
        js.position[i] = float(closed)
    attachment = node.place_attachment(tcp)
    future.world.collision_objects = [o for o in future.world.collision_objects if o.id != attachment.object.id]
    replace_payload(future.robot_state, [attachment])
    # The empty snapshot retains the specimen on the platen. The shared
    # transport is only valid when both worlds match this exact candidate.
    options = {}
    if paired and lane.same_world(future):
        options['empty_return'] = (opened_scene.robot_state, retreat)
    else:
        plan_segments(node, 'validate_retreat', scene_override=opened_scene, trajectory_to_check=retreat[0],
                      home_path=retreat[1])
        at_view = copy.copy(opened_scene)
        at_view.robot_state = node.pick_end_state(opened_scene.robot_state, retreat[1])
        plan_segments(node, 'validate_retreat', scene_override=at_view, trajectory_to_check=home)
    held = continuous['validation_paths'] if continuous else [paths[s] for s in ARM_STAGES[2:]]
    # The native checker samples up to 8 mm either side of a rail position.
    # Cover the whole stroke on the private scene before entry: a compressed
    # specimen need not close at the width of its visual bounding box.
    lower = model_finger_position(node.side, motor_to_finger(node.side, 0.))
    sweeps = []
    for k in range(math.ceil((opened - lower) / .016)):
        start = lower + k * .016
        span = min(.008, (opened - start) / 2)
        sweeps.append(dict(center_m=start + span, span_m=span))
    if getattr(getattr(node, 'pick_planner', None), 'platen_sweeps', False) is True:
        plan_segments(node, 'validate_transfer', scene_override=future, held_paths=held,
                      platen_sweeps=sweeps, source_support=native_support(node.region), **options)
        sweeps = []
    for sweep in sweeps:  # Native workers without multi-interval support.
        trial = copy.copy(future)
        trial.robot_state = copy_robot_state(future.robot_state)
        for i in fingers:
            trial.robot_state.joint_state.position[i] = sweep['center_m']
        plan_segments(node, 'validate_transfer', scene_override=trial, held_paths=held,
                      platen_finger_span_m=sweep['span_m'], source_support=native_support(node.region))
    report['_platen_retreat'] = retreat
    report['_platen_attachment'] = attachment
    node.log('PLATEN_RETURN_CHECKED', loaded=True, empty=True, width_mm=closed*2000.,
             checked_width_mm=[lower*2000., opened*2000.])


class EmptyPickReturned(RuntimeError):
    """The pick failed, but the open arm is already back at HOME."""


def return_empty(node, job, retreat, check, miss, environment, *, reopen=False):
    if node.moving or node.stop_event.is_set():
        raise miss
    node.state(True)
    check()
    node.assert_scan_empty()
    if environment_snapshot(node.route_scene()) != environment:
        raise RuntimeError('Workcell collision geometry changed before empty return') from miss
    if reopen and not node.pick_gripper(True):
        raise RuntimeError('Empty gripper failed to reopen') from miss

    def check_open():
        status, joints = check()
        if not abs(status['raw'][node.side][6] - open_position(node.side)) <= math.radians(5):
            raise RuntimeError('Empty return requires fully open jaws')
        return status, joints

    check_open()
    set_phase(node, 'RETURN_HOME', f'{node.side}: missed pick, following checked empty return')
    node.log('PLATEN_EMPTY_RETURN_START', reason=str(miss))
    for path in retreat:
        move_with_lease(node, path, check=check_open, settle=path is retreat[-1])
    _, q = check_open()
    if not all(abs(q[f'{node.side}_joint{i}']) <= math.radians(3) for i in range(1,7)):
        raise RuntimeError('Empty return did not reach HOME') from miss
    job.update(held=False, home_reached=True)
    record_empty_home(node, job, node.side, open_position(node.side))
    node.verification = dict(node.verification, action='returned_empty')
    node.log('SPECIMEN_VERIFICATION', **node.verification)
    node.log('PLATEN_EMPTY_RETURN_DONE', side=node.side)
    raise EmptyPickReturned(f'Pick failed; returned empty to HOME: {miss}') from miss


def execute_route(node, job, view, specimen, target, closed, paths, report=None):
    checked_at = 0.
    platen = job.get('source') == 'utm_platen'
    route_label = 'UTM platen' if platen else 'printer'
    if platen and not ((report or {}).get('_platen_retreat') and report.get('_platen_attachment')):
        raise RuntimeError('Missing preplanned UTM return')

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
        set_phase(node, stage.upper(), f'{node.side}: {stage} on MTC {route_label} route')
        move_with_lease(node, paths[stage], check=check, settle=settle)

    view.require_current_surface()
    if not node.pick_service(node.pick_apply, ApplyPlanningScene.Request(scene=specimen)).success:
        raise RuntimeError('MoveIt rejected the observed specimen')
    node.pick_cad_object = copy.deepcopy(node.pick_object) if job.get('vision_backend') == 'yolo_foundationpose' else None
    if platen:
        environment = environment_snapshot(node.route_scene())
    if job.get('start_from_home'):
        # Both the connected route and the empty HOME move have completed.
        # Timestamp the boundary without waiting for any recording client.
        from skill_markers import mark
        mark(node, 'pick_ready')
    move('pregrasp')
    move('grasp', settle=True)
    set_phase(node, 'CLOSE', 'Confirm contact with the specimen')
    close_at = time.monotonic()
    if platen:
        from utm_setdown import remember
        remember(node, None)
    try:
        contact = node.pick_gripper(False)
    except VerificationStopped as miss:
        if not platen or node.verification.get('outcome') != 'failure':
            raise
        state, _ = check()
        if not 0 <= state['raw'][node.side][6] < .10:
            raise
        return_empty(node, job, report['_platen_retreat'], check, miss, environment, reopen=True)
    if not contact:
        raise RuntimeError('Gripper did not confirm specimen contact')
    _, measured = check()
    if platen:
        width = sum(measured[f'{node.side}_gripper_joint{i}'] for i in (1, 2))
        node.log('PLATEN_CONTACT_CHECK', closed=True, measured_mm=width*1000., expected_mm=closed*2000.)
        current = node.route_scene()
        if environment_snapshot(current) != environment or payload_attachments(current.robot_state):
            raise RuntimeError('Workcell collision geometry changed before loaded return')
        js = node.pick_live_start(current.robot_state).joint_state
        contact_path = paths['grasp'].joint_trajectory
        validate_start(contact_path.joint_names, contact_path.points[-1].positions, dict(zip(js.name, js.position)))
        actual_attachment = report['_platen_attachment']
    else:
        held_start = node.pick_live_start((report or {}).get('_contact_seed') or read_robot_state(node))
        actual_attachment = node.place_attachment(
            fk(node.model, dict(zip(held_start.joint_state.name, held_start.joint_state.position)))[node.side + '_tcp'])
    geometry_at = time.monotonic()
    node.pick_attach_object(attachment=actual_attachment)
    attached_at = time.monotonic()
    job.update(attachment_id=actual_attachment.object.id, held=True)
    held_stages = [name for name in ('lift','exit','observation','home','held_pose') if name in paths]
    continuous = (report or {}).get('_continuous_paths', {}).get('lift')
    if not platen:
        held_paths = continuous['validation_paths'] if continuous else [paths[name] for name in held_stages]
        plan_segments(view, 'validate_transfer', held_paths=held_paths,
                      source_support=native_support(view.region))
    if callable(getattr(node, 'log', None)):
        node.log('MTC_HANDOFF_TIMING', close_to_geometry_s=geometry_at-close_at,
                 apply_attachment_s=attached_at-geometry_at, loaded_check_s=time.monotonic()-attached_at)
    if continuous:
        set_phase(node, 'LIFT', f'{node.side}: {" → ".join(continuous["targets"])} on MTC {route_label} route')
        from skill_markers import mark
        mark(node, 'lift', continuous, paths)
        move_with_lease(node, continuous['trajectory'], check=check, settle=held_stages[-1] in ('home','held_pose'))
    else:
        for stage in held_stages:
            move(stage, settle=stage == 'home')
    _, final_joints = check()
    attachments = payload_attachments(read_robot_state(node))
    if [(a.object.id, a.link_name) for a in attachments] != [(job['attachment_id'], node.side + '_tcp')]:
        raise RuntimeError('Held specimen attachment was lost')
    if 'held_pose' in paths:
        if not all(abs(final_joints[j]-q) <= math.radians(3) for j,q in job['held_goal'].items()):
            raise RuntimeError('Loaded return did not reach taught pose')
        job['held_goal_reached'] = True
    elif platen and not all(abs(final_joints[f'{node.side}_joint{i}']) <= math.radians(3) for i in range(1,7)):
        raise RuntimeError('Loaded return did not reach HOME')
    job['exit_reached'] = True
    job['home_reached'] = held_stages[-1] == 'home'


def move_with_lease(node, path, **options):
    path.joint_trajectory.header.frame_id = 'object-scan:' + node.route_lease_token
    node.pick_run_trajectory(path, **options)


def run_printer_pick(node, job):
    from mtc_continuation import load_continuation
    printer = job['source']
    platen = printer == 'utm_platen'
    preferred = printer.removeprefix('printer_')
    sides = (preferred, 'left' if preferred == 'right' else 'right') if job['side'] == 'auto' else (job['side'],)
    physical = job['operation'] == 'run'
    scaling = rviz_planning_scaling()
    errors = []
    for side in sides:
        job.pop('empty_home', None)
        observing = at_view = entering = False
        departure = HomeDeparture() if job.get('start_from_home') else None
        observation = None
        home_pending = scene_pending = None
        try:
            if platen:
                view = node
                node.require_current_surface()
                if node.region.surface != printer:
                    raise RuntimeError('Current workcell source differs from the requested platen')
                revision, bed_revision = node.surface_revision, None
            else:
                layout = d555_layout(printer)
                view = _PrinterPlanningView(node, ROOT, printer, layout)
                body, bed_height = _printer(layout, printer)
                revision, bed_revision = view.revision, view.bed_revision
            node.select_arm(side)
            state, joints = node.state(physical)
            node.assert_scan_empty()
            camera = fk(node.model, joints)[side + '_camera_color_optical_frame']
            try:
                if not platen:
                    _require_view(camera, body, None, bed_height=bed_height)
                already_at_view = True
            except ValueError:
                already_at_view = False
            job.update(assigned_side=side, layout_revision=revision, bed_revision=bed_revision,
                       plan_complete=False, held=False, home_reached=False)
            folder = node.run_dir / (f'platen-specimen-{side}' if platen else f'printer-specimen-{side}')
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
                    if not platen:
                        _require_view(camera, body, None, bed_height=bed_height)
                    if physical:
                        # Already stationary at the authored observation pose.
                        # Reading the frame and preparing an empty return path
                        # are independent; neither operation commands motion.
                        view.require_current_surface()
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
                        diff = (home_motion.home_scene(node, source=scene_pending.result())
                                if scene_pending is not None else home_motion.home_scene(node))
                        return home_motion.plan(node, home, diff)
                    # Continue directly from the fresh frame into inference.
                    # The independent empty-return plan must finish before any
                    # pickup execution, and is also awaited on error recovery.
                    if physical:
                        # This single-worker queue orders capture -> current scene -> HOME.
                        # The support diff reads only the fixed fixtures and ACM. Pickup
                        # refreshes live joints and independently checks the world again
                        # before execution. Never retain a scene across operations.
                        if getattr(node, 'pick_planner', None) is not None:
                            scene_pending = capture_pool.submit(node.route_scene)
                        home_pending = capture_pool.submit(prepare_home)
                        home_path = None
                    else:
                        home_path = prepare_home()
                    observation = PrinterObservation(printer, side, revision, camera, None,
                                                     bed_revision, home_path)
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
                    move_with_lease(node, observation.path, check=check_view, for_capture=True)

                at_view = True
                observing = False
                if not physical:
                    node.wait_wrist_ready()
                view.require_current_surface()
                set_phase(node, 'CAPTURE', f'{side} D405: capture specimen on {printer}')
                meta = capture_pending.result() if capture_pending is not None else capture_frame(node, side, folder)
                if physical and not platen:
                    meta = refresh_printer_frame(node, side, folder, meta, view, layout, printer)
                measurement = None
                if not platen:
                    node.printer_planning_view = view
                    lease.callback(setattr, node, 'printer_planning_view', None)
                continuation = load_continuation(job)
                node.prepared_continuations = {}
                specimen, target, width, paths, report = specimen_route(
                    node, observation, view, measurement, scaling, capture=(folder, meta), physical=physical,
                    vision_backend=job.get('vision_backend', 'graspnet'), mtc=job.get('mtc'),
                    scene_pending=scene_pending,
                    **({'during': job['during_grasp']} if 'during_grasp' in job else {}),
                    continuation=continuation if continuation is None or continuation['side'] == side else None,
                    **({'home_pending': home_pending} if platen or job.get('during_grasp') or departure else {}),
                    **({'departure': departure} if departure else {}),
                    **({'held_goal': job.get('held_goal')} if platen else {}))
                if home_pending is not None:
                    observation = replace(observation, home_path=home_pending.result())
                job.update(plan_complete=True, mtc_graph=report['mtc_graph'])
                if physical:
                    entering = True
                    node.grasp_goal_side = side
                    execute_route(node, job, view, specimen, target, width, paths, report)
                    endpoint = ('taught pose via HOME' if job.get('held_goal_reached') else
                                'home' if job['home_reached'] else 'platen exit' if platen else 'printer exit')
                    set_phase(node, 'DONE', f'{side}: {endpoint} with the specimen from {printer}')
                else:
                    detail = 'platen pickup and held return planned' if platen else 'saved printer pickup route and connected placement planned'
                    set_phase(node, 'PLANNED', f'{side}: {detail}')
                return
        except Exception as exc:
            # The motion phase owns recovery, regardless of the sensor or planner exception.
            # ExitStack has joined the planning queue. A failed HOME future is
            # not a second failed movement. Do not await or execute it again.
            home_error = home_pending.exception() if home_pending is not None else None
            if departure and departure.sent:
                # The arm left the observation pose. Never send that trajectory twice
                # if inference or the connected transfer failed while it was moving.
                at_view = False
                if not departure.reached:
                    node.recovery_required = True
                    raise
                if not entering:
                    record_empty_home(node, job, side, open_position(side))
            if at_view and physical and not entering and home_error is not None:
                node.recovery_required = True
                prefix = '' if exc is home_error else f'{exc}; '
                reason = f'{prefix}{side}: empty HOME preplanning failed, no return sent: {home_error}'
                node.log('MTC_PRINTER_ARM_REJECTED', printer=printer, side=side, reason=reason,
                         failure_phase='empty_home_preplanning', return_sent=False)
                raise RuntimeError(reason) from home_error
            node.log('MTC_PRINTER_ARM_REJECTED', printer=printer, side=side, reason=str(exc))
            if isinstance(exc, EmptyPickReturned) and not (node.moving or node.route_cleanup_token):
                raise  # Never replay the view-to-HOME path or try the other arm.
            if (observing or entering or node.moving or node.route_cleanup_token
                    or getattr(node,'recovery_required',False) or (at_view and node.stop_event.is_set())):
                node.recovery_required = True
                raise
            if node.stop_event.is_set():
                raise
            if at_view and physical:
                try:
                    require_empty_return(node, side)
                    if home_pending is not None:
                        observation = replace(observation, home_path=home_pending.result())
                    set_phase(node, 'RETURN_HOME', f'{side}: return on the preplanned exterior path')
                    if platen:
                        node.require_current_surface()
                    else:
                        _checked_layout(ROOT, printer, observation.layout_revision)
                    with ExitStack() as home_lease:
                        node.route_lease('claim')
                        home_lease.callback(node.finish_route_lease)
                        move_with_lease(node, observation.home_path)
                    _, joints = node.state(True)
                    if max(abs(joints[f'{side}_joint{i}']) for i in range(1, 7)) > math.radians(3):
                        raise RuntimeError('Exterior return did not reach home')
                    record_empty_home(node, job, side, open_position(side))
                    if job.get('job_id') and not job.get('empty_home'):
                        raise RuntimeError('Empty return feedback unverified')
                except Exception as home_error:
                    node.recovery_required = True
                    raise RuntimeError(f'{exc}; empty home return failed: {home_error}') from home_error
            errors.append(f'{side}: {exc}')
    label = 'UTM platen' if platen else 'Printer'
    raise RuntimeError(f'{label} pickup unavailable: ' + '; '.join(errors))
