#!/usr/bin/env python3
"""Compare saved poses and independent survey points to the current MoveIt model, offline."""
import argparse
import json
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/rebot_vr_mock'))
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS, fk
from rebot_vr_mock.model import build_model
from rebot_vr_mock.utm_scene import UTMSceneModel
from rebot_vr_mock.workcell import data_root


def numeric(value, shape, label):
    arr = np.asarray(value)
    if arr.shape != shape or arr.dtype.kind not in 'iuf' or not np.isfinite(arr).all():
        raise ValueError(f'Invalid {label}, expected finite numbers of shape {shape}')
    return arr.astype(float)


def rigid(value):
    t = numeric(value, (4, 4), 'rigid transform')
    rot = t[:3, :3]
    if not (np.allclose(t[3], [0, 0, 0, 1], atol=1e-7, rtol=0)
            and np.allclose(rot.T @ rot, np.eye(3), atol=1e-6, rtol=0)
            and abs(np.linalg.det(rot) - 1) < 1e-6):
        raise ValueError('Transform must be a proper rigid pose')
    return t


def capture_poses(model, path):
    data = json.loads(path.read_text())
    side = data['side']
    if side not in CAMERA_SERIALS:
        raise ValueError(f'{path}: unknown arm')
    frame = side + '_camera_color_optical_frame'
    if data['serial'] != CAMERA_SERIALS[side] or data['frame'] != frame:
        raise ValueError(f'{path}: wrist serial, side and optical frame must agree')
    # Generic FK defaults missing joints to the home pose. A capture cannot.
    keys = [f'{side}_joint{i}' for i in range(1, 7)]
    angles = numeric([data['joints'][k] for k in keys], (6,), 'measured arm joints in radians')
    poses = fk(model, dict(zip(keys, angles)))
    saved = rigid(data['nominal_world_camera'] if 'table_registration' in data else data['world_camera'])
    current = poses[frame]
    distance = np.linalg.norm(current[:3, 3] - saved[:3, 3])
    angle = Rotation.from_matrix(current[:3, :3].T @ saved[:3, :3]).magnitude()
    # Serialization/FK consistency only. These tolerances are not physical accuracy limits.
    audit = dict(capture=str(path), side=side, translation_delta_mm=float(distance * 1000),
                 rotation_delta_deg=float(np.degrees(angle)), matches_model=bool(distance < 1e-6 and angle < 1e-5))
    return audit, poses


def check_survey(model, path, limit_mm):
    survey = json.loads(path.read_text())
    if survey['schema'] != 'rebot.frame-survey.v1' or not isinstance(survey['samples'], list) or not survey['samples']:
        raise ValueError('Expected a nonempty rebot.frame-survey.v1 survey')
    results = []
    front = None
    captures = {}
    if 'front' in survey:
        media = json.loads((ROOT / 'config/media.json').read_text())
        if survey['front']['serial'] != media['cameras']['front']['serial_number_or_name']:
            raise ValueError('Front camera serial differs from the configured D555')
        front = rigid(survey['front']['world_from_color_optical'])
    for index, sample in enumerate(survey['samples'], 1):
        frame = sample['frame']
        if not isinstance(frame, str):
            raise ValueError(f'Sample {index}: expected a frame name')
        if frame == 'front_camera_color_optical_frame':
            if front is None:
                raise ValueError('D555 verification requires an independently supplied front transform')
            t = front
        else:
            side = frame.split('_', 1)[0]
            if side not in CAMERA_SERIALS or frame not in (side + '_tcp', side + '_camera_color_optical_frame'):
                raise ValueError(f'Unknown survey frame: {frame}')
            capture = (path.parent / sample['capture']).resolve()
            if capture not in captures:
                captures[capture] = capture_poses(model, capture)
            audit, poses = captures[capture]
            if side != audit['side'] or not audit['matches_model']:
                raise ValueError(f'Sample {index}: capture side or recorded camera transform differs from model')
            t = poses[frame]
        result = dict(sample=index, frame=frame)
        if frame.endswith('_tcp'):
            if sample['gripper'] not in ('hard', 'soft'):
                raise ValueError('Specify the gripper mounted at TCP measurement')
            result['gripper'] = sample['gripper']
            predicted = t[:3, 3]  # Touch point at the modeled working origin.
        else:
            point = numeric(sample['optical_point_m'], (3,), 'optical point (m)')
            if point[2] <= 0:
                raise ValueError('Optical point must be in front of the camera')
            predicted = t[:3, :3] @ point + t[:3, 3]
        error = predicted * 1000 - numeric(sample['survey_world_mm'], (3,), 'surveyed world point (mm)')
        error_mm = float(np.linalg.norm(error))
        results.append(dict(result, delta_xyz_mm=error.tolist(), error_mm=error_mm,
                            within_limit=error_mm <= limit_mm))
    return dict(limit_mm=limit_mm, samples=results, all_within_limit=all(r['within_limit'] for r in results))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, action='append', default=[], help='D405 capture metadata.json')
    parser.add_argument('--survey', type=Path, help='Independent measured points in rebot.frame-survey.v1 format')
    parser.add_argument('--max-error-mm', type=float, help='Acceptance limit per surveyed point')
    args = parser.parse_args(argv)
    if args.survey and (args.max_error_mm is None or not np.isfinite(args.max_error_mm) or args.max_error_mm <= 0):
        parser.error('--survey requires a positive finite --max-error-mm')
    if args.max_error_mm is not None and not args.survey:
        parser.error('--max-error-mm requires --survey')
    try:
        model = ET.fromstring(build_model(data_root() / 'vendor')[0])
        utm = UTMSceneModel()
        home = fk(model, {})
        report = {'world_datum': 'tabletop, X=0 at UTM end, +Y on left',
                  'base_origins_world_m': {s: home[s+'_base_link'][:3, 3].tolist() for s in CAMERA_SERIALS},
                  'utm_model_gap_mm': utm.gap_mm, 'platen_centers_world_m': utm.contact_points(utm.gap_mm),
                  'captures': [capture_poses(model, path)[0] for path in args.capture],
                  'survey': check_survey(model, args.survey, args.max_error_mm) if args.survey else None}
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return int(any(not c['matches_model'] for c in report['captures'])
               or bool(report['survey'] and not report['survey']['all_within_limit']))


if __name__ == '__main__':
    raise SystemExit(main())
