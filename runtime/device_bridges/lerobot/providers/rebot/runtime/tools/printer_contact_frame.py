"""Resolve a D555 printer frame in the arm's D405 observation coordinates."""
import json
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS


def _path(root, side, printer):
    return root / '.runtime' / 'grasp-search' / f'entrance-{side}-{printer}.json'


def _entity(layout, printer):
    return next(e for e in layout['entities'] if e['id'] == printer)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as handle:
        json.dump(value, handle, allow_nan=False)
    Path(handle.name).replace(path)


def _calibration(root, layout, printer, side):
    """Map a live D555 body to this arm. Never cache a world goal or bed Z."""
    entity = _entity(layout, printer)
    try:
        saved = json.loads(_path(root, side, printer).with_suffix('.fit.json').read_text())
        if (saved['arm'] != side or saved['printer'] != printer
                or saved['serial'] != CAMERA_SERIALS[side]):
            return None
        if saved['revision'] != layout['revision'] or saved['body'] != entity['world_transform']:
            # Only D555 registrations can carry a local extrinsic forward.
            if not (saved.get('d555') and str(entity.get('source','')).lower().startswith('d555')):
                return None
        local = np.asarray(saved['body_correction'], dtype=float)
        if local.shape != (4, 4) or not np.isfinite(local).all():
            return None
        return local
    except (OSError, KeyError, ValueError, TypeError):
        return None


def complete_entrance(root, layout, printer, meta, fit):
    """Keep measured axes. Fill only missing axes from the same camera's calibration."""
    side = meta.get('side')
    if (side not in CAMERA_SERIALS or meta.get('serial') != CAMERA_SERIALS[side]
            or not fit.get('accepted') or fit.get('observed_dof') not in (['y'], ['y','yaw'])
            or 'world_correction' not in fit):
        return fit
    prior = _calibration(root, layout, printer, side)
    if prior is None:
        return fit
    body = np.asarray(_entity(layout, printer)['world_transform'])
    current = np.asarray(fit['world_correction'])
    if current.shape != (4,4) or current.dtype.kind not in 'fi' or not np.isfinite(current).all():
        return fit
    local = np.linalg.solve(body, current @ body)
    local[0,3] = prior[0,3]
    if 'yaw' not in fit['observed_dof']:
        local[:2,:2] = prior[:2,:2]
    return dict(fit, retained_dof=[d for d in ('x','yaw') if d not in fit['observed_dof']],
                world_correction=(body @ local @ np.linalg.inv(body)).tolist(),
                translation_body_m=local[:2,3].tolist(),
                yaw_correction_deg=float(np.degrees(np.arctan2(local[1,0], local[0,0]))))


def record_frame(root, layout, printer, meta, entrance, *, capture=None):
    """Separate the last observation from the last full D555-to-arm calibration."""
    side = meta['side']
    if meta['serial'] != CAMERA_SERIALS.get(side):
        return None
    if not entrance.get('retained_dof'):
        entrance = complete_entrance(root, layout, printer, meta, entrance)
    report = dict(arm=side, serial=meta['serial'], printer=printer,
                  frame_received_time=meta['frame_received_time'],
                  revision=layout['revision'], body=_entity(layout, printer)['world_transform'],
                  entrance=entrance)
    path = _path(root, side, printer)
    if capture is not None and Path(capture).resolve().is_relative_to(path.parent.resolve()):
        report['capture'] = str(Path(capture).resolve().relative_to(path.parent.resolve()))
    try:
        if (entrance.get('observed_dof') == ['x','y','yaw']
                and contact_body(root, layout, printer, side, capture=report) is not None):
            body = np.asarray(report['body'])
            local = np.linalg.solve(body, np.asarray(entrance['world_correction']) @ body)
            source = str(_entity(layout, printer).get('source', ''))
            _write(path.with_suffix('.fit.json'), dict(report, body_correction=local.tolist(),
                                                       d555=source.lower().startswith('d555')))
        _write(path, report)
    except OSError:
        logging.getLogger(__name__).warning('Cannot persist printer observation', exc_info=True)
    return report


def contact_body(root, layout, printer, side, *, capture=None, standalone=False):
    """Inverse of cloud-to-scene registration, applied once to the body pose.

    Never adjust authored tip coordinates or move other D555-world equipment.
    Paired contact uses the same resolved correction as the current cloud.
    """
    if standalone:
        try:
            capture = json.loads(_path(root, side, printer).read_text())
        except (OSError, ValueError):
            capture = {}
        body = np.asarray(_entity(layout, printer)['world_transform'])
        if (capture.get('revision') != layout['revision'] or capture.get('body') != body.tolist()
                or not (capture.get('entrance') or {}).get('accepted')):
            local = _calibration(root, layout, printer, side)
            if local is not None:
                capture = dict(arm=side, printer=printer, serial=CAMERA_SERIALS[side],
                               revision=layout['revision'],body=body.tolist(),
                               entrance=dict(accepted=True, observed_dof=['x','y','yaw'],
                                             world_correction=body @ local @ np.linalg.inv(body)))
    if (not isinstance(capture, dict) or capture.get('arm') != side
            or capture.get('printer') != printer or capture.get('serial') != CAMERA_SERIALS.get(side)
            or capture.get('revision') != layout['revision']):
        return None
    fit = capture.get('entrance')
    entity = _entity(layout, printer)
    if (not isinstance(fit, dict) or not fit.get('accepted')
            or set(fit.get('observed_dof', []) + fit.get('retained_dof', [])) != {'x','y','yaw'}
            or capture.get('body') != entity['world_transform']):
        return None
    body = np.asarray(entity['world_transform'])
    transform = np.asarray(fit.get('world_correction'))
    if transform.shape != (4, 4) or transform.dtype.kind not in 'fi' or not np.isfinite(transform).all():
        return None
    # Rigid planar transforms only. The translation envelope is defined at
    # the printer origin, not at the workcell origin.
    if (not np.allclose(transform[2:], np.eye(4)[2:])
            or not np.allclose(transform[:3,:3].T @ transform[:3,:3], np.eye(3))
            or not np.isclose(np.linalg.det(transform), 1.)):
        return None
    measured = np.linalg.solve(transform, body)
    if (np.linalg.norm(measured[:2,3] - body[:2,3]) > .06
            or transform[0,0] < np.cos(np.deg2rad(10))):
        return None
    return measured
