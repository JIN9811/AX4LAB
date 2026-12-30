"""Face contact geometry, checked without a planner or actuator connection."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.gripper_assets import collision_mesh
from rebot_vr_mock.model import build_model
from rebot_vr_mock.workcell import data_root
from utm_specimen_faces import specimen_face_candidates


def test_right_platen_mirrors_successful_level_contact_not_the_rolled_wrist():
    from specimen_face_grasp import specimen_face_choices
    source = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    box = np.eye(4)
    box[:3, 3] = [-.28, -.02, .100]
    box[:3, :3] = Rotation.from_euler('z', -12, degrees=True).as_matrix()
    raw = box.copy()
    raw[:3, :3] = Rotation.from_euler('xyz', [71, 24, 168], degrees=True).as_matrix()
    choices, targets = specimen_face_choices(box, np.array([.088, .074, .030]), source, .05,
        candidates=[([.9, .07], raw, raw, {})], side='right')
    _, pose, _, gap = targets[choices[0]['index']]
    # Reflection of a left-arm approach at -168 degrees about the world XZ plane.
    np.testing.assert_allclose(pose[:3, :3], Rotation.from_euler('xyz', [0, 24, 168],
                               degrees=True).as_matrix(), atol=1e-9)
    assert gap == pytest.approx(.08)
    assert all(abs(t[2, 1]) < 1e-9 and np.isclose(t[2, 3], .088) for _, t, _, _ in targets.values())


def test_right_platen_uses_full_observed_span_at_reachable_graspnet_heading():
    from specimen_face_grasp import specimen_face_choices
    source = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    box = np.eye(4)
    box[:3, 3] = [-.285, -.015, .100]
    box[:3, :3] = Rotation.from_euler('z', 45, degrees=True).as_matrix()
    raw = box.copy()
    raw[:3, :3] = Rotation.from_euler('xyz', [71, 29, 155], degrees=True).as_matrix()
    angle = np.linspace(0., 2*np.pi, 360, endpoint=False)
    points = np.column_stack((.041*np.cos(angle), .058*np.sin(angle), 0*angle)) @ box[:3, :3].T + box[:3, 3]
    heading = np.array([-.906307787, .422618262, 0.])
    visible = points[(points - box[:3,3]) @ heading < .018]
    def solve(cloud):
        return specimen_face_choices(box, np.array([.084, .118, .030]), source, .05,
            candidates=[([.9, .07], raw, raw, {})], side='right', platen_points=cloud,
            platen_contacts=visible,
            reachable=lambda t: t[0, 0] < -.8 and .37 < t[1, 0] < .41)
    choices, targets = solve(points)
    first = choices[0]
    index, target, _, _ = targets[first['index']]
    assert index == 0 and target[2, 3] == pytest.approx(.088)
    np.testing.assert_allclose(target[:3, :3], Rotation.from_euler('xyz', [0,24,155],
                               degrees=True).as_matrix(), atol=1e-9)
    assert .044 < first['closed_finger'] < .045
    # The highlight on the far side cannot pull the hand past the visible part.
    # Depth interval [-56.28, 18] mm, then 12 mm bite / cos(24 degrees).
    assert (target[:3, 3] - box[:3, 3]) @ heading == pytest.approx(-.006, abs=.0002)
    # A real protrusion on either side must not be dropped to create a fit.
    assert solve(np.vstack([points, box[:3,3]+target[:3,1]*.062])) == ([], {})


def test_relaxed_table_contact_preserves_graspnet_pitch_but_levels_and_centers_jaws():
    from specimen_face_grasp import relaxed_level_contacts, grasp_alignment_cost
    box = np.eye(4); box[:3, 3] = [.3, 0., .025]
    source = Region(.3, 0., 0., .3, surface='table')
    original = np.eye(4)
    original[:3, :3] = Rotation.from_euler('zyx', [17., 24., 12.], degrees=True).as_matrix()
    original[:3, 3] = [.31, .01, .035]
    rows = [(np.zeros(17), original, original, {})]
    result = list(relaxed_level_contacts(box, [.05]*3, source, rows, [0]))
    assert result
    target = result[0][1]
    assert abs(target[2, 1]) < 1e-12
    np.testing.assert_allclose(target[:3, 0], original[:3, 0])
    np.testing.assert_allclose(target[:3, :3].T @ target[:3, :3], np.eye(3), atol=1e-12)
    relative = np.linalg.inv(target) @ box
    assert relative[0, 3] == pytest.approx(-.024)
    assert relative[1, 3] == pytest.approx(0.)
    assert grasp_alignment_cost(target, box) < grasp_alignment_cost(original, box)


def scene():
    source = Region(.2725, 0., 0., .545, surface='table', depth=.9)
    destination = Region(-.285, .010, 0., .148, surface='utm_platen', z=.085,
                         circle=True, ceiling=.367)
    box = np.eye(4)
    box[:3, 3] = [.22, 0., .025]
    return box, np.array([.051, .051, .050]), source, destination


@pytest.mark.parametrize('side', ['left', 'right'])
def test_overhead_table_fallback_uses_same_box_and_platen_point(side):
    from utm_specimen_faces import overhead_table_candidates
    from utm_placement import utm_placement_point

    box, dims, source, destination = scene()
    choices, results = overhead_table_candidates(box, dims, source, destination, .05, side)
    assert choices and len(choices) == len(results)
    for candidate in results.values():
        np.testing.assert_allclose(candidate['target'] @ candidate['relative'], box, atol=1e-9)
        np.testing.assert_allclose(candidate['object_final'][:2, 3], utm_placement_point(destination, side)[:2])
    assert not overhead_table_candidates(box, dims, source, destination, .02, side)[0]


def clipped_contact(triangles, target, box, dimensions):
    """Integrate actual planar jaw mesh within the specimen's face bounds."""
    local = np.linalg.inv(box) @ target
    triangles = triangles @ local[:3, :3].T + local[:3, 3]
    areas, centers = [], []
    for triangle in triangles:
        polygon = list(triangle)
        for axis in (0, 1, 2):
            for sign in (-1, 1):
                result = []
                for first, last in zip(polygon, polygon[1:] + polygon[:1]):
                    a = dimensions[axis] / 2 - sign * first[axis]
                    b = dimensions[axis] / 2 - sign * last[axis]
                    if a >= 0:
                        result.append(first)
                    if (a >= 0) != (b >= 0):
                        result.append(first + (last - first) * a / (a - b))
                polygon = result
        for i in range(1, len(polygon) - 1):
            triangle = np.array([polygon[0], polygon[i], polygon[i + 1]])
            area = np.linalg.norm(np.cross(triangle[1] - triangle[0], triangle[2] - triangle[0])) / 2
            if area > 1e-15:
                areas.append(area)
                centers.append(triangle.mean(axis=0))
    if not areas:
        return 0., float('inf')
    center = np.average(centers, weights=areas, axis=0)
    # A face is offset from the object center by its half-width; measure the
    # remaining distance along the face (forward and vertical coordinates).
    return sum(areas), np.linalg.norm(center[[1, 2]])


@pytest.mark.parametrize('side', ['left', 'right'])
def test_table_pad_contact_moves_toward_face_center_without_changing_place(side):
    box, dims, source, destination = scene()
    choices, results = specimen_face_candidates(box, dims, source, destination, .05,
                                                side=side, limit=5)
    frames = fk(ET.fromstring(build_model(data_root() / 'vendor')[0]), {})
    vertices, faces = collision_mesh('hard', 'left')
    tcp_jaw = np.linalg.inv(frames[side + '_tcp']) @ frames[side + '_gripper_left']
    vertices = vertices @ tcp_jaw[:3, :3].T + tcp_jaw[:3, 3]
    triangles = vertices[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-30)
    triangles = triangles[(abs(normals[:, 1]) > .99) & (abs(triangles[:, :, 1]).max(axis=1) < .0002)]
    # The inner jaw surface at closed travel lies on TCP Y=0; shift it onto
    # the cube side while retaining its real X/Z contact shape.
    triangles[:, :, 1] = -dims[0] / 2
    legacy = ((30, .028, .028), (42, .028, .032), (36, .028, .029),
              (50, .028, .032), (56, .027, .035))
    for result, (pitch, bite, height) in zip(results.values(), legacy, strict=True):
        assert result['pitch_deg'] == pitch
        target = result['target']
        previous = target.copy()
        angle = np.radians(pitch)
        previous[:3, 3] = box[:3, 3]
        previous[1, 3] += (bite - np.sin(angle) * (.025 - height)) / np.cos(angle)
        previous[2, 3] = height
        old_area, old_distance = clipped_contact(triangles, previous, box, dims)
        area, distance = clipped_contact(triangles, target, box, dims)
        assert distance < old_distance - .002
        assert area > old_area
        assert result['object_settled'][2, 3] == pytest.approx(.110)
        assert target[2, 3] > source.z + .015
    assert all(abs(result['target'][2, 1]) < 1e-12 for result in results.values())


def test_left_table_route_does_not_receive_recorded_right_arm_seeds():
    box, dims, source, destination = scene()
    left, _ = specimen_face_candidates(box, dims, source, destination, .05, side='left', limit=1)
    right, _ = specimen_face_candidates(box, dims, source, destination, .05, side='right', limit=1)
    assert 'pregrasp_seed' not in left[0]
    assert 'carry_seed' not in left[0]
    assert len(right[0]['pregrasp_seed']) == len(right[0]['carry_seed']) == 6


@pytest.mark.parametrize('yaw', [0., .7])
def test_printer_uses_level_face_jaws_and_table_pitch_order_from_tilted_graspnet(yaw):
    from specimen_face_grasp import specimen_face_choices
    box, dims, source, _ = scene()
    box[:3, :3] = Rotation.from_euler('z', yaw).as_matrix()
    raw = np.eye(4)
    raw[:3, :3] = box[:3, :3] @ Rotation.from_euler('xyz', [.4, .6, np.pi / 2]).as_matrix()
    raw[:3, 3] = box[:3, 3] + [.02, .01, .01]
    candidates = [(np.array([.9, .05]), raw, raw, {'right_joint1': 0.})]
    choices, targets = specimen_face_choices(box, dims, source, .05, candidates=candidates)
    # Each orientation is considered at its original longest gap first;
    # shorter distance variants cannot consume the entire orientation budget.
    angles = []
    for choice in choices[:30]:
        candidate, target, flipped, gap = targets[choice['index']]
        assert candidate == 0
        assert abs(target[2, 1]) < 1e-12
        assert max(abs(box[:3, :2].T @ target[:3, 1])) == pytest.approx(1.)
        assert abs((box[:3, 3] - target[:3, 3]) @ target[:3, 1]) < 1e-12
        assert abs((box[:3, 3] - target[:3, 3]) @ target[:3, 0]) <= .024 + 1e-9
        np.testing.assert_allclose(np.asarray(choice['grasp']['position']) - choice['pregrasp']['position'],
                                   target[:3, 0] * gap, atol=1e-12)
        if not flipped:
            angles.append(round(np.degrees(np.arcsin(-target[2, 0]))))
    assert angles[:3] == [0, 10, 15]
    assert {30, 42, 36, 50, 56} <= set(angles)
    assert {round(item[3], 2) for item in targets.values()} == {.04, .06, .08}


def test_left_printer_prefers_the_shallow_contact_that_can_reach_scale_and_utm():
    from specimen_face_grasp import specimen_face_choices
    box, dims, source, _ = scene()
    target = np.eye(4)
    target[:3, 3] = box[:3, 3]
    raw = [(np.array([.9, .05]), target, target, {})]
    _, choices = specimen_face_choices(box, dims, source, .05, candidates=raw, side='left')
    _, grasp, _, _ = choices[0]
    assert np.degrees(np.arcsin(-grasp[2, 0])) == pytest.approx(0.)
    assert grasp[2, 3] == pytest.approx(source.z + dims[2] / 2)


def test_printer_screens_opening_reachability_and_preserves_raw_order():
    from specimen_face_grasp import specimen_face_choices
    box, dims, source, _ = scene()
    raw = []
    for yaw in (0., np.pi):
        target = np.eye(4)
        target[:3, :3] = Rotation.from_euler('z', yaw).as_matrix()
        target[:3, 3] = box[:3, 3]
        raw.append((np.array([.9, .05]), target, target, {}))
    seen = []
    def reachable(target):
        seen.append(target.copy())
        return target[0, 0] < -.5
    choices, targets = specimen_face_choices(box, dims, source, .05, candidates=raw,
                                            order=[1, 0], reachable=reachable)
    assert choices
    assert targets[choices[0]['index']][0] == 1
    assert all(value[1][0, 0] < -.5 for value in targets.values())
    assert len(seen) <= 72  # Face, relaxed-level and raw orientations; no per-gap IK duplication.
    choices, targets = specimen_face_choices(box, dims, source, .026, candidates=raw)
    assert choices == [] and targets == {}


def test_printer_rejects_approaches_blocked_by_support():
    from specimen_face_grasp import specimen_face_choices
    box, dims, source, _ = scene()
    raw = [(np.array([.9, .05]), np.eye(4), np.eye(4), {})]
    class Blocked:
        z = source.z
        contains = staticmethod(source.contains)
        approach_clear = staticmethod(lambda *_: False)
    assert specimen_face_choices(box, dims, Blocked(), .05, candidates=raw) == ([], {})


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('surface', ['table', 'printer_left', 'printer_right'])
def test_alignment_preference_keeps_reachable_graspnet_orientation(side, surface):
    from specimen_face_grasp import specimen_face_choices
    box, dims, source, _ = scene()
    source = Region(source.x, source.y, source.yaw, source.size, surface=surface)
    raw_pose = np.eye(4)
    raw_pose[:3, :3] = Rotation.from_euler('xyz', [.15, .4, .2]).as_matrix()
    raw_pose[:3, 3] = box[:3, 3]
    raw = [(np.array([.9, .05]), raw_pose, raw_pose, {})]
    choices, targets = specimen_face_choices(box, dims, source, .05, candidates=raw,
        side=side, reachable=lambda pose: np.allclose(pose, raw_pose))
    assert choices
    assert all(np.allclose(targets[c['index']][1], raw_pose) for c in choices)
    assert len({c['index'] for c in choices}) == len(choices)


@pytest.mark.parametrize("sign,side", [(1, "right"), (-1, "left")])
def test_turned_printer_specimen_keeps_shallow_bite_through_guides(sign, side):
    from printer_clearance import guide_clearances
    from specimen_face_grasp import printer_entry_contacts, PRINTER_PREFERRED_BITE_M

    bed = Region(.796, -sign * .302, -np.pi/2, .256, surface="printer_"+side, z=.273)
    box = np.eye(4)
    angle = np.deg2rad(-sign * 15)
    c, s = np.cos(angle), np.sin(angle)
    box[:2, :2] = [[c, -s], [s, c]]
    box[:3, 3] = [.815, bed.y + sign * .016, .299]
    dims = np.array([.050, .057, .052])
    contacts = list(printer_entry_contacts(box, dims, bed, .05))
    assert contacts
    for _, t in contacts:
        assert guide_clearances([t], bed)[0] >= 0.
        assert t[2, 1] == pytest.approx(0.)
        assert (t[:3, 3] - box[:3, 3]) @ t[:3, 0] == pytest.approx(PRINTER_PREFERRED_BITE_M)
    assert not list(printer_entry_contacts(box, dims, bed, .024))
    box[:2, :2] = np.eye(2)
    assert not list(printer_entry_contacts(box, dims, bed, .05))
