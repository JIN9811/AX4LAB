"""MTC exterior D405 observations for a D555 printer registration pass."""
from contextlib import ExitStack
import json
import time

import numpy as np

from printer_wrist_bed import (ROOT, _checked_layout, _joints, _printer,
                               _require_view, plan_observation)


def _capture(node, observation, folder):
    from specimen_observation import capture_frame

    printer, side = observation.printer, observation.side
    layout = _checked_layout(ROOT, printer, observation.layout_revision, observation.bed_revision)
    body, height = _printer(layout, printer)
    _, before = node.pick_check()
    frames = []
    for i in range(3):
        current = folder / f'frame-{i}'
        meta = capture_frame(node, side, current)
        _, after = node.pick_check()
        if np.ptp([_joints(before), _joints(meta['joints']), _joints(after)], axis=0).max() > .01:
            raise RuntimeError('Robot moved during D405 alignment capture')
        _require_view(np.asarray(meta['world_camera']), body, observation.camera, bed_height=height)
        frames.append(current)
    return frames


def _observe(node, printer, layout):
    from mtc_printer_pick import move_with_lease
    from moveit_motion import rviz_planning_scaling

    side = printer.removeprefix('printer_')
    node.select_arm(side)
    folder = node.run_dir / printer
    folder.mkdir()
    _checked_layout(ROOT, printer, layout['revision'], layout.get('bed_revision', 0))
    observation = plan_observation(node, printer, scaling=rviz_planning_scaling(), alignment=True)
    node.wait_wrist_ready()

    def check():
        _checked_layout(ROOT, printer, observation.layout_revision, observation.bed_revision)
        return node.pick_check()

    node.phase, node.detail = 'OBSERVE', f'Align {printer} from the exterior D405 view'
    node.publish()
    move_with_lease(node, observation.path, check=check, for_capture=True)
    try:
        node.phase, node.detail = 'CAPTURE', f'Capture {side} D405 and measured joints'
        node.publish()
        return _capture(node, observation, folder)
    finally:
        # A camera fault still returns an empty arm. Stop, motion faults and
        # changed collision geometry invalidate the planned return.
        if not node.stop_event.is_set() and not node.moving:
            check()
            node.phase, node.detail = 'RETURN_HOME', f'Return {side} arm from alignment'
            node.publish()
            move_with_lease(node, observation.home_path, check=check)
            node.log('PRINTER_ALIGNMENT_HOME', side=side)


def capture_printers(node, printers):
    """Use one reservation for both cameras. Only register after both returns."""
    previous = node.side
    layout = _checked_layout(ROOT, printers[0])
    arms = [key.removeprefix('printer_') for key in printers]
    node.assert_scan_empty()
    for side in arms:
        if node.camera_controls.modes[side] == 'disabled':
            raise RuntimeError(f'Connect {side} D405 before aligning')
    node.wrist_capture = node.camera_controls.open_session(arms, node.run_dir/'worker.log')
    with ExitStack() as scope:
        node.route_lease('claim')
        scope.callback(node.finish_route_lease)
        captures = {key: _observe(node, key, layout) for key in printers}
        node.select_arm(previous)
    _checked_layout(ROOT, printers[0], layout['revision'], layout.get('bed_revision', 0))
    report = dict(run=node.run_dir.name, revision=layout['revision'],
                  bed_revision=layout.get('bed_revision', 0), captured_at=time.time(),
                  cameras={k: [str(p.relative_to(node.run_dir)) for p in v] for k,v in captures.items()})
    (node.run_dir/'wrist-alignment.json').write_text(json.dumps(report, indent=2))
    node.log('PRINTER_ALIGNMENT_CAPTURED', **report)
    node.phase, node.detail = 'ALIGNED_VIEWS', 'Exterior D405 captures complete. Arms returned HOME.'


def scene_request(path, payload=None):
    from urllib.request import Request, urlopen
    body = json.dumps(payload).encode() if payload is not None else None
    req = Request('http://127.0.0.1:8795/api/' + path, body, {'Content-Type': 'application/json'})
    with urlopen(req, timeout=5) as response:
        return json.load(response)


def validate_request(job, layout):
    targets = job['targets']
    if (not isinstance(targets, list) or not set(targets) <= {'scale','printer_left','printer_right'}
            or not any(t.startswith('printer_') for t in targets) or len(set(targets)) != len(targets)):
        raise ValueError('Choose one or both printers')
    if (layout['revision'], layout.get('bed_revision', 0)) != (job['revision'], job['bed_revision']):
        raise ValueError('The saved workcell changed before printer alignment')
    return tuple(p for p in ('printer_left', 'printer_right') if p in targets)


def update_contacts(root, run_dir, layout, printers):
    """Anchor tool contact to the final body frame using the same exterior captures."""
    from printer_contact_frame import record_frame
    from printer_entrance_registration import register_entrance

    result = {}
    cameras = json.loads((run_dir / 'wrist-alignment.json').read_text())['cameras']
    for key in printers:
        body, height = _printer(layout, key)
        fits = []
        for folder in cameras[key]:
            path = run_dir / folder
            meta = json.loads((path / 'metadata.json').read_text())
            if 'printer_' + meta['side'] != key:
                raise ValueError('Wrist and printer do not match')
            with np.load(path / 'rgbd.npz') as frame:
                _, fit = register_entrance(frame['xyz'], frame['mask'],
                                           np.asarray(meta['world_camera']), body, height)
            if fit.get('accepted') and fit['observed_dof'] == ['x', 'y', 'yaw']:
                fits.append((meta, fit))
        if not fits:
            result[key] = 'no full entrance fit'
            continue
        # Select a real frame near the median, comparing rotations at the bed edge.
        offsets = np.asarray([[*fit['translation_body_m'], .128*np.deg2rad(fit['yaw_correction_deg'])]
                              for _, fit in fits])
        nearest = np.linalg.norm(offsets - np.median(offsets, axis=0), axis=1).argmin()
        meta, fit = fits[nearest]
        saved = record_frame(root, layout, key, meta, fit)
        result[key] = saved['frame_received_time'] if saved else 'uncalibrated wrist'
    return result


def run_alignment(node):
    """Keep all motion in the physical worker and all layout writes in Virtual Lab."""
    from grasp_bed_refresh import require_moveit_revision
    from grasp_search_cli import ensure_tracking

    job = node.alignment
    saved = scene_request('layout')
    printers = validate_request(job, saved['layout'])
    latest = scene_request('position-update').get('job') or {}
    if latest.get('status') in ('queued','capturing','measuring','saving'):
        raise RuntimeError('A workcell measurement is already running')
    if not node.camera_controls.d555_enabled():
        raise RuntimeError('Connect D555 before paired alignment')
    ensure_tracking()
    capture_printers(node, printers)
    if node.stop_event.is_set():
        raise InterruptedError('Alignment canceled')
    node.phase, node.detail = 'MEASURING', 'Arms HOME. Registering D555 and the new wrist views'
    node.publish()
    result = scene_request('position-update', dict(targets=job['targets'], etag=saved['etag'],
                                                   wrist_run=node.run_dir.name))['job']
    if result.get('wrist_run') != node.run_dir.name:
        raise RuntimeError('The scene service did not acknowledge this wrist session')
    job['measurement_id'] = result['id']
    deadline = time.monotonic() + 235.
    while result['status'] in ('queued', 'capturing', 'measuring', 'saving'):
        if time.monotonic() > deadline:
            raise RuntimeError('Check Virtual Lab for the D555 measurement result')
        time.sleep(.6)
        result = scene_request('position-update/' + job['measurement_id'])['job']
    if result['status'] not in ('succeeded', 'partial'):
        raise RuntimeError(result['message'])
    job.update(revision=result['revision'], bed_revision=result['bed_revision'])
    for printer in printers:
        while True:
            try:
                require_moveit_revision(ROOT, result['revision'], printer, bed_revision=result['bed_revision'])
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.25)
    layout = _checked_layout(ROOT, printers[0], result['revision'], result['bed_revision'])
    job['contacts'] = update_contacts(ROOT, node.run_dir, layout, printers)
    ensure_tracking()
    node.phase, node.detail = 'ALIGNED', 'D555 and wrist views applied in MoveIt'
    node.log('PRINTER_ALIGNMENT_APPLIED', **job)


def register_service(node, group):
    from rcl_interfaces.srv import SetParametersAtomically
    from rcl_interfaces.msg import ParameterType
    import uuid

    def request(req, reply):
        try:
            param, = req.parameters
            if param.name != 'alignment' or param.value.type != ParameterType.PARAMETER_STRING:
                raise ValueError('Expected one alignment request')
            args = json.loads(param.value.string_value)
            validate_request(args, scene_request('layout')['layout'])
            active = dict(id=uuid.uuid4().hex, targets=args['targets'], revision=args['revision'],
                          bed_revision=args['bed_revision'], status='capturing', message='Planning D405 exterior views')
            ok, reason = node.command('align_printers', alignment=active)
            reply.result.successful = ok
            reply.result.reason = json.dumps(active) if ok else reason
        except Exception as exc:
            reply.result.successful = False
            reply.result.reason = str(exc)
        return reply

    return node.create_service(SetParametersAtomically, '/grasp_search/align_printers',
                               request, callback_group=group)
