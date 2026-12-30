"""Pair the overhead body with the matching wrist view of the build plate."""
import json
import math
import time
from pathlib import Path

import cv2
import numpy as np


def plate_center(rgb, xyz, intrinsics, bed_camera, size_mm):
    """Project opposing RGB edge pairs onto the measured plate, not the part."""
    points = xyz[::3, ::3].reshape(-1, 3)
    p = points @ bed_camera[:3, :3].T + bed_camera[:3, 3]
    keep = (np.isfinite(p).all(1) & (abs(p[:, 2]) < .022)
            & (np.max(abs(p[:, :2]), axis=1) < size_mm*.00040))
    p = p[keep]
    for tol in (.008, .004, .0025):
        if len(p) < 180 or min(np.ptp(p[:, :2], axis=0)) < .09:
            raise ValueError('Insufficient visible plate')
        # Start near the median so the sample and reflections cannot tilt the fit.
        slope = np.linalg.lstsq(np.c_[p[:, :2], np.ones(len(p))], p[:, 2], rcond=None)[0]
        p = p[abs(p[:, 2]-p[:, :2]@slope[:2]-slope[2]) < tol]
    if len(p) < 180 or np.linalg.norm(slope[:2]) > .12:
        raise ValueError('Inconsistent plate plane')
    # The removable steel sheet extends ~2 mm past each printable edge.
    half = round(size_mm / 2 + 2)
    limit = 45
    span = half + limit + 14
    ticks = np.arange(-span, span+1)
    x, y = np.meshgrid(ticks, ticks)
    z = x*slope[0]+y*slope[1]+1000*slope[2]
    grid = (np.dstack((x,y,z))*.001-bed_camera[:3, 3]) @ bed_camera[:3, :3]
    if grid[:, :, 2].min() < .05:
        raise ValueError('Plate outside camera field')
    fx, fy, cx, cy = intrinsics
    uv = (grid[:, :, :2]/grid[:, :, 2:]*[fx,fy]+[cx,cy]).astype('f')
    view = cv2.remap(rgb, uv, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    # The gold plate separates from grey walls in chroma even under glare.
    colour = np.clip(view[:, :, 0].astype('f')-view[:, :, 2]+5, 0, 44)*2
    colour = cv2.GaussianBlur(colour, (5, 5), 1.2)
    scores = []
    centers = np.arange(-limit,limit+1)+span
    for angle in np.arange(-6., 6.01, .5):
        matrix = cv2.getRotationMatrix2D((span, span), angle, 1)
        rotated = cv2.warpAffine(colour, matrix, (len(ticks),len(ticks)))
        axes = []
        for i, image in enumerate((rotated, rotated.T)):
            # Exclude the central pull tab from the front/back fit.
            rows = (abs(ticks) <= 85) if i == 0 else ((abs(ticks) >= 70) & (abs(ticks) <= 95))
            band = image[rows]
            def edge(sign):
                a = centers + sign * half
                return np.clip(band[:,a-sign*4]-band[:,a+sign*4],0,45).mean(0)
            low, high = edge(-1), edge(1)
            quality = low+high
            j = quality.argmax()
            axes.append((int(centers[j]-span),float(low[j]),float(high[j])))
        scores.append((sum(l+h for _,l,h in axes),angle,axes))
    _, angle, axes = max(scores)
    # This angle only deskews the local image. D555 still owns body yaw.
    a = math.radians(angle)
    delta = np.array([[math.cos(a),-math.sin(a)],[math.sin(a),math.cos(a)]]) @ [k[0] for k in axes]
    observed = [min(l,h) > 12 and l+h > 30 and abs(d) < limit for d,l,h in axes]
    if not any(observed):
        raise ValueError('Opposite plate edges not visible')
    return delta, observed, dict(plane_points=len(p), edge_contrast=axes, image_angle_deg=float(angle))


def fuse(runtime, printer, overhead, down_mm, *, now=None):
    """Absolute optical fixes on a new D555 result. Never add to the last fused pose."""
    side = printer.removeprefix('printer_')
    folder = runtime/'.runtime/grasp-search'
    original = overhead.copy()
    try:
        wrist = json.loads((folder/f'entrance-{side}-{printer}.json').read_text())
        age = (now if now is not None else time.time())-wrist['frame_received_time']
        if not (0 <= age <= 1200 and wrist['printer'] == printer and wrist['arm'] == side):
            raise ValueError('No recent paired wrist view')
        path = (folder / wrist['capture']).resolve()
        if not path.is_relative_to(folder.resolve()):
            raise ValueError('Unrelated capture')
        meta = json.loads((path/'metadata.json').read_text())
        if (meta['side'] != side or meta['serial'] != wrist['serial'] or
                meta['frame_received_time'] != wrist['frame_received_time'] or meta.get('hardware_fault')):
            raise ValueError('Unpaired wrist exposure')
        k = json.loads((runtime/'assets/ax4lab-scene/printer-kinematics.json').read_text())
        center = [0., k['bed_center_y_m'], (k['bed_zero_surface_height_mm']-down_mm)/1000]
        camera = np.asarray(meta['world_camera'], dtype=float)
        nominal = np.asarray(wrist['body'], dtype=float)
        if (camera.shape != (4,4) or nominal.shape != (4,4)
                or not np.isfinite([camera, nominal]).all()):
            raise ValueError('Invalid camera or body transform')
        # Deskew in the coordinate system at exposure. A changing coarse ICP
        # estimate must not move the search window around the saved RGB image.
        bed = nominal.copy()
        bed[:3,3] += bed[:3,:3] @ center
        if np.linalg.norm(nominal[:2,3]-original[:2,3]) > .05:
            raise ValueError('Printer moved outside paired view')
        with np.load(path/'rgbd.npz',allow_pickle=False) as frame:
            delta, observed, metrics = plate_center(frame['color'],frame['xyz'],meta['intrinsics'],
                                                  np.linalg.solve(bed,camera), k['bed_size_m']*1000)
        # Direct, close-range edge observation carries three quarters of XY.
        # Preserve D555-only axes, global heading and the separate bed Z joint.
        measured = bed[:2,3] + bed[:2,:2] @ (delta*.001)
        current = original[:2,3] + original[:2,:3] @ center
        difference = original[:2,:2].T @ (measured - current) * 1000.
        if np.linalg.norm(difference) > 55:
            raise ValueError('The two observations refer to different printer poses')
        correction = np.where(observed, difference*.75, 0.)
        result = original.copy()
        result[:2,3] += original[:2,:2] @ (correction*.001)
        return result, dict(source='d555_icp_d405_plate', camera=side, frame_time=wrist['frame_received_time'],
                            observed_xy=observed, wrist_residual_mm=difference.tolist(),
                            applied_bed_xy_mm=correction.tolist(), **metrics)
    except (OSError, KeyError, ValueError, TypeError, np.linalg.LinAlgError, cv2.error) as exc:
        return original, dict(source='d555_icp', reason=str(exc))
