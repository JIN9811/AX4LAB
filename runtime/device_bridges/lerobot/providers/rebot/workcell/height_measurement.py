"""Observed support and bed planes. No device commands or assumed last bed height."""
import copy
import math
import cv2
import numpy as np
from bed_calibration import fit_plane, bed_down_from_height
from position_registration import local_points
from layout import transforms


def camera_plane_above_support(support, world_from_camera, height_m):
    """A model-height constraint, NOT a measurement of a reflective surface."""
    t = np.asarray(world_from_camera, float)
    n = np.asarray(support['normal'], float)
    d = float(support['d']) - n[2] * height_m
    return {'normal': (t[:3, :3].T @ n).tolist(),
            'd': float(n @ t[:3, 3] + d)}


def height_summary(values_mm, minimum=3):
    values = np.asarray(values_mm, float)
    values = values[np.isfinite(values)]
    issues = []
    if len(values) < minimum:
        issues.append('높이의 유효 반복 관측이 부족합니다')
    std = float(values.std()) if len(values) else None
    if std is not None and std > 2:
        issues.append('높이 반복 관측 표준편차가 2mm를 넘습니다')
    return {'accepted': not issues, 'height_mm': float(np.median(values)) if len(values) else None,
            'frame_std_mm': std, 'valid_frames': len(values), 'issues': issues}


def support_update(planes, layout):
    """Move the measured desk parent once; its seated children retain local Z."""
    desk = next(e for e in layout['entities'] if e['id'] == 'desk')
    pose = transforms(layout)['desk']
    if np.linalg.norm(pose[:2, 2]) > 1e-4:
        raise ValueError('기울어진 책상의 높이 갱신은 지원하지 않습니다')
    xy = pose[:2, 3]
    heights = []
    for plane in planes:
        n = np.asarray(plane['normal'])
        if abs(n[2]) < math.cos(math.radians(5)):
            continue
        heights.append(-(n[:2] @ xy + plane['d']) / n[2] * 1000)
    result = height_summary(heights)
    adjusted = copy.deepcopy(layout)
    if result['accepted']:
        # Keep the raw camera plane for relative bed heights. Translate the
        # observed support once into the robot frame, never add to prior Z.
        mount_offset = desk.get('equipment_offset_mm', 0.)
        top = result['height_mm'] - mount_offset
        xyz = desk['xyz_mm'].copy()
        xyz[2] += top - (pose[2, 3] * 1000 + desk.get('top_mm', 748.))
        next(e for e in adjusted['entities'] if e['id'] == 'desk')['xyz_mm'] = xyz
        result.update(xyz_mm=xyz, height_world_mm=top, equipment_offset_mm=mount_offset,
                      source='observed_white_desk_plane')
    return result, adjusted


def bed_surface(relative_world, uv, valid, pose, image_shape, *, height_range_m=(.070, .350)):
    """Find a connected horizontal surface inside the printer's open chamber.

    A front margin permits uncertain body XY and a partially visible build plate.
    Walls, top frame/AMS and floor are excluded by plane orientation and height.
    Image connectivity prevents glass reflections elsewhere joining the plate.
    """
    p = local_points(np.asarray(relative_world), pose)
    h, w = image_shape[:2]
    pix = np.clip(np.asarray(uv).astype(int), [0, 0], [w - 1, h - 1])
    low, high = height_range_m
    region = (valid & (abs(p[:, 0]) < .16) & (p[:, 1] > -.215) & (p[:, 1] < .12)
              & (p[:, 2] > low) & (p[:, 2] < high))
    if region.sum() < 80:
        raise ValueError('프린터 내부 베드의 깊이점이 부족합니다')
    hist, edges = np.histogram(p[region, 2], np.arange(low, high + .004, .004))
    candidates = []; tried = []
    for idx in np.argsort(hist)[::-1]:
        if hist[idx] < 40 or len(tried) >= 6:
            break
        height = edges[idx] + .002
        if any(abs(height - v) < .012 for v in tried):
            continue
        tried.append(height)
        mask = region & (abs(p[:, 2] - height) < .008)
        raster = np.zeros((h, w), np.uint8); raster[pix[mask, 1], pix[mask, 0]] = 1
        raster = cv2.morphologyEx(raster, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(raster)
        if count < 2:
            continue
        label = 1 + np.argmax(stats[1:, 4]); mask &= labels[pix[:, 1], pix[:, 0]] == label
        try:
            plane = fit_plane(p[mask], threshold_m=.003)
        except ValueError:
            continue
        n = np.asarray(plane['normal'])
        if abs(n[2]) < math.cos(math.radians(5)):
            continue
        keep = mask & (abs(p @ n + plane['d']) < .003)
        height_mm = float(np.median(p[keep, 2]) * 1000)
        hull = cv2.convexHull(pix[keep].astype(np.int32)).reshape(-1, 2).tolist()
        candidates.append({'height_above_support_mm': height_mm, 'plane': plane, 'image_polygon': hull})
    if not candidates:
        raise ValueError('벽·반사점을 제외한 베드 평면을 확인하지 못했습니다')
    return max(candidates, key=lambda v: v['plane']['points'])


def summarize_bed(observations, errors):
    result = height_summary([v['height_above_support_mm'] for v in observations])
    result.update(height_above_support_mm=result['height_mm'], observations=observations, rejected_frames=errors)
    if result['accepted']:
        try:
            result['bed_down_mm'] = bed_down_from_height(result['height_mm'], 342.2)
        except ValueError as err:
            result['accepted'] = False; result['issues'].append(str(err))
    result['method'] = 'connected_depth_plane_in_printer_chamber'
    return result
