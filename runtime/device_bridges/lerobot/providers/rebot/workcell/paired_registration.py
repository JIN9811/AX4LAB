"""Fuse one physical alignment run with D555 ICP in printer-local axes."""
import json
import math
import re
import sys
import time
from pathlib import Path

import numpy as np

from wrist_registration import plate_center


def read_views(runtime, run, layout, printer, *, now=None):
    """Read only the matching three synchronized frames from a completed pass."""
    if not isinstance(run, str) or not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{6}', run):
        raise ValueError('Invalid wrist observation id')
    base = (runtime / '.runtime/grasp-search').resolve()
    path = (base / run).resolve()
    if path.parent != base:
        raise ValueError('Invalid wrist observation directory')
    doc = json.loads((path/'wrist-alignment.json').read_text())
    folders = [f'{printer}/frame-{i}' for i in range(3)]
    if (doc['run'] != run or doc['revision'] != layout['revision']
            or doc['bed_revision'] != layout.get('bed_revision', 0)
            or doc['cameras'].get(printer) != folders):
        raise ValueError('Wrist views do not match the requested printer and scene')
    if not 0 <= (time.time() if now is None else now) - doc['captured_at'] < 300:
        raise ValueError('Expired wrist observation')
    return [path/f for f in folders]


def measure_views(runtime, run, layout, printer, *, now=None):
    from layout import transforms
    for sub in ('tools', 'src/rebot_vr_mock'):
        folder = str(runtime/sub)
        if folder not in sys.path:
            sys.path.insert(0, folder)
    from printer_entrance_registration import register_entrance
    from printer_wrist_bed import _measure_captures, _printer, BED_CENTER_Y, BED_SIZE

    folders = read_views(runtime, run, layout, printer, now=now)
    body = transforms(layout)[printer]
    entity = next(e for e in layout['entities'] if e['id'] == printer)
    scene = dict(layout, entities=[dict(entity, world_transform=body.tolist())])
    side = printer.removeprefix('printer_')
    _, stamp, planes, errors = _measure_captures(scene, printer, side, folders)
    if not 0 <= (time.time() if now is None else now)-stamp <= 360:
        raise ValueError('Expired D405 exposure')
    _, height = _printer(scene, printer)
    center = np.array([0., BED_CENTER_Y, height])
    bed = body.copy()
    bed[:3, 3] += bed[:3, :3] @ center
    edges, entrances, angles = [], [], []
    for f in folders:
        meta = json.loads((f/'metadata.json').read_text())
        camera = np.asarray(meta['world_camera'])
        with np.load(f/'rgbd.npz', allow_pickle=False) as frame:
            fix, evidence = register_entrance(frame['xyz'], frame['mask'], camera, body, height)
            if evidence['accepted']:
                local = np.linalg.solve(body, np.linalg.solve(fix, body))
                dof = evidence['observed_dof']
                entrances.append([float(local[i, 3]*1000) if axis in dof else None
                                  for i, axis in enumerate(('x', 'y'))])
                if 'yaw' in dof:
                    angles.append(math.degrees(math.atan2(local[1, 0], local[0, 0])))
            try:
                delta, seen, _ = plate_center(frame['color'], frame['xyz'], meta['intrinsics'],
                                              np.linalg.solve(bed, camera), BED_SIZE*1000)
            except ValueError:
                continue
            edges.append([float(d) if ok else None for d, ok in zip(delta, seen)])
    heights = [float(p['height_above_support_mm']) for p in planes]
    return dict(run=run, camera=side, frame_time=stamp, frame_count=len(folders),
                entrance_xy_mm=entrances, entrance_yaw_deg=angles, edges_mm=edges,
                heights_mm=heights, rejected_planes=errors, world_bed=bed[:3, 3].tolist(),
                body_xy=body[:2, :2].tolist(), bed_center=center.tolist())


def consensus(values, spread=4.):
    """Two agreeing exposures suffice if a highlight obscures the third."""
    valid = sorted(float(x) for x in values if x is not None and math.isfinite(x))
    if len(valid) < 2:
        return None
    median = float(np.median(valid))
    cluster = [x for x in valid if abs(x - median) <= spread / 2]
    return float(np.median(cluster)) if len(cluster) >= 2 else None


def fuse_views(overhead, views):
    # Plate edges measure the bed center directly. A single upright gives
    # depth but cannot locate the center laterally. Keep unsupported axes
    # on D555. The uprights' raw yaw also includes wrist mount bias.
    edges = [consensus(row[i] for row in views['edges_mm']) for i in range(2)]
    entrance = [consensus(row[i] for row in views['entrance_xy_mm']) for i in range(2)]
    observed = [v is not None for v in edges]
    if not any(observed):
        raise ValueError('No repeatable opposing bed edges in the D405 burst')
    current = overhead[:2, 3] + overhead[:2, :3] @ views['bed_center']
    axes = np.asarray(views['body_xy'])
    measured = np.asarray(views['world_bed'][:2]) + axes @ np.array([e or 0. for e in edges])*.001
    residual = axes.T @ (measured - current) * 1000.
    if np.linalg.norm(residual) > 55.:
        raise ValueError('D555 and D405 disagree on printer location')
    correction = np.where(observed, .75*residual, 0.)
    result = overhead.copy()
    result[:2, 3] += axes @ (correction * .001)
    return result, dict(views, source='d555_icp_d405_burst', observed_xy=observed,
                        bed_delta_mm=edges, entrance_delta_mm=entrance,
                        observed_yaw_deg=consensus(views['entrance_yaw_deg'], 1.),
                        wrist_residual_mm=residual.tolist(), applied_bed_xy_mm=correction.tolist(),
                        remaining_xy_mm=[float(v) if flag else None for v,flag in zip(residual-correction,observed)])
