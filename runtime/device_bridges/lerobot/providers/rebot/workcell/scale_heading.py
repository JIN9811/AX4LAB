"""Scale yaw from straight RGB fascia edges, not coloured-patch centroids.

The pan supplies position and the coarse blue direction only selects the front.
No device or layout writes occur here. The panel-height plane is an explicit
projection approximation; it is not a new measurement of the pan or body Z.
"""
import math
import cv2
import numpy as np
from table_alignment import pixels_on_plane
from height_measurement import camera_plane_above_support


def _weighted_median(values, weights):
    order = np.argsort(values)
    return float(values[order[np.searchsorted(np.cumsum(weights[order]), weights.sum() / 2)]])


def estimate_heading(rgb, intrinsics, camera, pan_xy, approximate_direction,
                     body_mask=None, fallback_height_m=.045):
    """Return (unit world XY direction toward pan, observation details).

    A broad object-relative LCD/fascia strip excludes the circular pan and
    neighbouring printer. Multiple long, parallel physical edges must agree.
    Failure raises ValueError so the caller can retain the saved orientation.
    """
    rgb = np.asarray(rgb)
    pan = np.asarray(pan_xy, float)
    coarse = np.asarray(approximate_direction, float)
    if (rgb.ndim != 3 or rgb.shape[2] != 3 or pan.shape != (2,) or coarse.shape != (2,)
            or not np.isfinite(pan).all() or not np.isfinite(coarse).all()
            or np.linalg.norm(coarse) < .5):
        raise ValueError('저울 직선 방향 입력이 유효하지 않습니다')
    coarse = coarse / np.linalg.norm(coarse)
    tangent = np.array([-coarse[1], coarse[0]])
    t = np.asarray(camera['world_from_color'], float)
    support = camera['support_plane_world']
    normal = np.asarray(support['normal'], float)
    plane = camera_plane_above_support(support, t, fallback_height_m)
    k = np.array([[intrinsics['fx'], 0, intrinsics['ppx']],
                  [0, intrinsics['fy'], intrinsics['ppy']], [0, 0, 1]])

    def project(coords):
        xy = pan + np.asarray(coords) @ np.array([coarse, tangent])
        z = -(xy @ normal[:2] + support['d']) / normal[2] + fallback_height_m
        world = np.c_[xy, z]
        points = (world - t[:3, 3]) @ t[:3, :3]
        if np.any(points[:, 2] <= 0):
            raise ValueError('저울 직선 관측 영역이 카메라 뒤에 있습니다')
        p, _ = cv2.projectPoints(points, np.zeros(3), np.zeros(3), k, np.asarray(intrinsics['coeffs']))
        return p[:, 0]

    polygon = project([[-.185, -.112], [-.073, -.112], [-.073, .112], [-.185, .112]])
    roi = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillConvexPoly(roi, np.rint(polygon).astype(np.int32), 1)
    if body_mask is not None:
        mask = np.asarray(body_mask)
        if mask.shape != roi.shape:
            raise ValueError('저울 직선 관측 마스크 크기가 맞지 않습니다')
        # The depth foreground intentionally erodes one silhouette pixel.
        roi &= cv2.dilate((mask != 0).astype(np.uint8), np.ones((5, 5), np.uint8))
    edges = cv2.Canny(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), 40, 100)
    edges[roi == 0] = 0
    length_pixels = np.linalg.norm(np.diff(project([[-.12, -.0275], [-.12, .0275]]), axis=0))
    minimum = max(14, int(length_pixels))
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=max(10, int(minimum * .65)),
                            minLineLength=minimum, maxLineGap=3)
    if lines is None:
        raise ValueError('저울 본체·표시부 직선이 충분히 보이지 않습니다')
    candidates = []
    for line in lines[:, 0]:
        pixels = line.reshape(2, 2)
        q = pixels_on_plane(pixels, intrinsics, plane)
        world = q @ t[:3, :3].T + t[:3, 3]
        axis = world[1, :2] - world[0, :2]
        length = float(np.linalg.norm(axis))
        if not .055 <= length <= .24:
            continue
        axis /= length
        direction = np.array([axis[1], -axis[0]])
        if direction @ coarse < 0:
            direction = -direction
        angle = math.atan2(np.cross(coarse, direction), coarse @ direction)
        center = world[:, :2].mean(0) - pan
        if abs(angle) > math.radians(25) or not -.185 < center @ coarse < -.073 or abs(center @ tangent) > .112:
            continue
        candidates.append(dict(pixels=line.tolist(), direction=direction, angle=angle,
                               length_m=length, offset_m=float(center @ direction)))
    if len(candidates) < 3:
        raise ValueError('저울 본체·표시부 평행 직선이 충분하지 않습니다')
    # Remove duplicate Hough detections of the same physical straight edge.
    distinct = []
    for row in sorted(candidates, key=lambda row: -row['length_m']):
        if not any(abs(row['offset_m'] - p['offset_m']) < .0025 and
                   abs(row['angle'] - p['angle']) < math.radians(1.5) for p in distinct):
            distinct.append(row)
    angles = np.array([p['angle'] for p in distinct])
    weights = np.array([min(p['length_m'], .16) for p in distinct])
    groups = [np.abs(angles - a) <= math.radians(3) for a in angles]
    selected = max(groups, key=lambda good: float(weights[good].sum()))
    if selected.sum() < 3:
        raise ValueError('저울 직선 방향을 여러 모서리에서 확인하지 못했습니다')
    delta = _weighted_median(angles[selected], weights[selected])
    spread = float(np.degrees(np.sqrt(np.average((angles[selected] - delta) ** 2, weights=weights[selected]))))
    if spread > 2.5:
        raise ValueError('저울 직선들의 방향이 일치하지 않습니다')
    c, s = np.cos(delta), np.sin(delta)
    direction = np.array([[c, -s], [s, c]]) @ coarse
    rows = [p for p, keep in zip(distinct, selected) if keep]
    details = dict(method='rgb_parallel_fascia_edges', heading_deg=float(np.degrees(np.arctan2(direction[1], direction[0]))),
                   selected_edge_count=len(rows), candidate_edge_count=len(candidates), spread_deg=spread,
                   projection_height_m=float(fallback_height_m), projection_height_source='existing_panel_height_approximation',
                   coarse_direction_used_for='front_back_and_search_roi_only',
                   selected_edges=[dict(pixels=p['pixels'], length_m=p['length_m'],
                       world_heading_deg=float(np.degrees(np.arctan2(p['direction'][1], p['direction'][0])))) for p in rows])
    return direction, details
