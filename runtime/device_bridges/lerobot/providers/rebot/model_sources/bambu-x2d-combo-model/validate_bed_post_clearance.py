#!/usr/bin/env python3
"""Check bed mesh projection over its full Z sweep against unchanged posts.

AABB separation only skips pairs already proven more than 1 mm apart. Near
pairs use projected mesh triangles, preserving the carriage's concave relief.
No convex-hull replacement of the moving support and no optional mesh packages.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial import ConvexHull

ROOT = Path(__file__).resolve().parent
CLEARANCE_M = .001
# The CAD relief uses a nominal 1 mm offset. Its round-corner polygon and
# export tessellation deviate by up to 0.025 mm; retain the actual measured
# triangle distance in the report rather than calling it an exact 1 mm gap.
TESSELLATION_TOLERANCE_M = .000025
EPS_M = 1e-8


def cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def clip_convex(triangle, boundary):
    vertices = list(triangle)
    for a, b in zip(boundary, np.roll(boundary, -1, axis=0)):
        output = []
        if not vertices:
            break
        for p, q in zip(vertices, vertices[1:] + vertices[:1]):
            dp, dq = cross(b - a, p - a), cross(b - a, q - a)
            inside_p, inside_q = dp >= -1e-14, dq >= -1e-14
            if inside_p:
                output.append(p)
            if inside_p != inside_q:
                output.append(p + (q - p) * dp / (dp - dq))
        vertices = output
    return np.asarray(vertices)


def area(polygon):
    if len(polygon) < 3:
        return 0.
    return float(abs(cross(polygon, np.roll(polygon, -1, axis=0)).sum()) * .5)


def point_segment_distance(points, edges):
    a, ab = edges[:, 0], edges[:, 1] - edges[:, 0]
    length2 = np.einsum('ij,ij->i', ab, ab)
    closest = np.inf
    for start in range(0, len(points), 256):
        delta = points[start:start + 256, None, :] - a
        t = np.clip(np.einsum('pij,ij->pi', delta, ab) / np.maximum(length2, 1e-30), 0, 1)
        d = delta - t[..., None] * ab
        closest = min(closest, float(np.sqrt(np.einsum('pij,pij->pi', d, d).min())))
    return closest


def projected_distance(vertices, faces, post_polygon):
    triangles = vertices[np.asarray(faces), :2]
    # Include nonhorizontal surfaces in the projection; their degenerate edges
    # also participate in the minimum-distance computation below.
    low, high = post_polygon.min(0), post_polygon.max(0)
    possible = np.all(triangles.max(1) >= low, axis=1) & np.all(triangles.min(1) <= high, axis=1)
    for triangle in triangles[possible]:
        if area(clip_convex(triangle, post_polygon)) > 1e-14:
            return 0.
    moving_edges = np.stack((triangles, np.roll(triangles, -1, axis=1)), axis=2).reshape(-1, 2, 2)
    post_edges = np.stack((post_polygon, np.roll(post_polygon, -1, axis=0)), axis=1)
    return min(point_segment_distance(vertices[:, :2], post_edges),
               point_segment_distance(post_polygon, moving_edges))


def top_overlap_area(vertices, faces, post_polygon):
    triangles = vertices[np.asarray(faces)]
    top = triangles[np.all(np.isclose(triangles[:, :, 2], vertices[:, 2].max(), atol=1e-8, rtol=0), axis=1)]
    return sum(area(clip_convex(t[:, :2], post_polygon)) for t in top)


def check(scene):
    parts = {p['name']: p for p in scene['parts']}
    bed = scene['links']['bed_z']
    origin = np.asarray(bed['origin'])
    travel = float(bed['limit'][1])
    failures, report, intersections = [], {}, []
    if any(name.startswith('entrance_') for name in parts):
        failures.append('The withdrawn entrance additions are still exported')
    for name in ('g00_b007', 'g00_b009'):
        post = np.asarray(parts[name]['vertices'])
        raw = json.loads((ROOT / 'sources/converted' / (name + '.json')).read_text())
        original = np.asarray(raw['vertices_mm']) / 1000
        actual = np.unique(np.round(post, 9), axis=0)
        expected = np.unique(np.round(original, 9), axis=0)
        if actual.shape != expected.shape or not np.allclose(actual, expected, atol=1e-8, rtol=0):
            failures.append(name + ': original post was altered')
        pmin, pmax = post.min(0), post.max(0)
        footprint = np.unique(post[:, :2], axis=0)
        # Original posts are convex, constant-section rounded rectangles.
        polygon = footprint[ConvexHull(footprint).vertices]
        nearest = None
        for moving in parts.values():
            if moving['link'] != 'bed_z':
                continue
            v = np.asarray(moving['vertices']) + origin
            low, high = v.min(0) - [0, 0, travel], v.max(0)
            if high[2] < pmin[2] or low[2] > pmax[2]:
                continue
            xy_lower_bound = float(np.linalg.norm(np.maximum(np.maximum(pmin[:2] - high[:2], low[:2] - pmax[:2]), 0)))
            if xy_lower_bound > CLEARANCE_M and nearest is not None and xy_lower_bound > nearest['gap_mm'] / 1000:
                continue
            gap = projected_distance(v, moving['faces'], polygon)
            if nearest is None or gap < nearest['gap_mm'] / 1000:
                nearest = {'part': moving['name'], 'gap_mm': round(gap * 1000, 6)}
            if gap <= EPS_M or gap < CLEARANCE_M - TESSELLATION_TOLERANCE_M - EPS_M:
                failures.append(f"{name}/{moving['name']}: swept mesh clearance {gap * 1000:.6f} mm")
                a = top_overlap_area(v, moving['faces'], polygon)
                if a > 1e-12:
                    intersections.append({'post': name, 'part': moving['name'],
                        'top_overlap_area_mm2': a * 1e6,
                        'extruded_support_overlap_mm3': a * (v[:, 2].max() - v[:, 2].min()) * 1e9})
        report[name] = nearest
    return {'passed': not failures, 'full_bed_travel_mm': travel * 1000,
            'nominal_clearance_mm': CLEARANCE_M * 1000,
            'tessellation_tolerance_mm': TESSELLATION_TOLERANCE_M * 1000,
            'minimum_accepted_mesh_clearance_mm': (CLEARANCE_M - TESSELLATION_TOLERANCE_M) * 1000,
            'method': 'XY projection of actual moving mesh triangles over complete vertical travel',
            'minimum_swept_mesh_clearance': report, 'intersections': intersections, 'failures': failures}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--scene', type=Path, default=ROOT / 'scene.json')
    parser.add_argument('--compare-before', type=Path)
    args = parser.parse_args()
    result = check(json.loads(args.scene.read_text()))
    if args.compare_before:
        result['before'] = check(json.loads(args.compare_before.read_text()))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['passed'] else 1)
