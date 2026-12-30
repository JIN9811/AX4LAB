"""Object-coordinate checks for the printer-to-platen path. No device IO."""
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.point_place import TOUCHDOWN_MARGIN_M
from scale_transfer_geometry import scale_transfer_candidates
from utm_placement import utm_placement_point


def test_centered_regrasp_keeps_measured_xy_when_last_descent_is_blocked(monkeypatch):
    from types import SimpleNamespace
    from threading import Event
    import table_setdown

    calls = []
    def paths(node, route, released, attachment, joints, target, scaling):
        calls.append(target[:3, 3])
        if len(calls) < 3:
            raise RuntimeError('Cartesian approach/lift incomplete or colliding (89.5%, code 1)')
        return 'down', 'up', .1

    monkeypatch.setattr(table_setdown, 'setdown_paths', paths)
    nominal = np.eye(4)
    nominal[:3, 3] = [.345, -.085, .060]
    s = table_setdown.TableSetdown(SimpleNamespace(stop_event=Event()), dict(table=dict(final=nominal)), {}, (.5,.5))
    s.joints = {}
    s.final = nominal.copy()
    s.final[:3, 3] += [.016, -.006, -.014]
    down, up, _, result = s._centered_paths(None, None)
    assert (down, up) == ('down', 'up')
    np.testing.assert_allclose(calls, [[.361,-.091,z] for z in (.046,.048,.050)])
    np.testing.assert_allclose(result[:3,3], calls[-1])


@pytest.mark.parametrize('side,axis', [('left', 'x'), ('right', 'y'), ('right', 'x'), ('left', 'y')])
@pytest.mark.parametrize('quarter_turn', [0, 1, 2, 3])
def test_print_axis_invariant_to_box_fit_and_yaw(side, axis, quarter_turn):
    bed = np.deg2rad(88. if side == 'right' else -89.)
    yaw = 19.
    print_frame = Rotation.from_euler('z', bed + np.deg2rad(yaw)).as_matrix()
    box = np.eye(4)
    box[:3, :3] = print_frame @ Rotation.from_euler('z', quarter_turn * np.pi / 2).as_matrix()
    dims = np.array([.040, .060, .050])
    if quarter_turn % 2:
        dims = dims[[1, 0, 2]]
    relative = np.eye(4)
    relative[:3, :3] = Rotation.from_euler('y', -15., degrees=True).as_matrix()
    relative[:3, 3] = [-.024, 0., -.006]
    pan = Region(.65, 0., size=.16, z=.27, surface='scale_pan', circle=True)
    platen = Region(-.285, 0., size=.15, z=.085, surface='utm_platen', circle=True, ceiling=.2)
    config = dict(axis=axis, point_xy_m=[.345, .085 if side == 'left' else -.085], print_yaw_deg=yaw)
    candidates, details = scale_transfer_candidates(
        relative, box, dims, pan, platen, side, .025, table_regrasp=config, printer_yaw_rad=bed,
        open_finger=.05, aligned_placements=True, limit=2)
    for choice in candidates:
        plan = details[choice['index']]
        np.testing.assert_allclose(choice['scale_regrasp'] @ plan['regrasp_relative'],
                                   choice['scale_settled_pose'], atol=1e-9)
        np.testing.assert_allclose(choice['table_grasp'] @ plan['table_relative'],
                                   choice['table_settled_pose'], atol=1e-9)
        np.testing.assert_allclose(choice['table_settled_pose'][:3, 3], [*config['point_xy_m'], .025])
        release = choice['place'] @ plan['table_relative']
        direction = box[:3, :3].T @ print_frame[:, int(axis == 'y')]
        assert abs(release[2, :3] @ direction) == pytest.approx(1.)
        point = utm_placement_point(platen, side, table_regrasp_axis=axis)
        np.testing.assert_allclose(point, [platen.x - .008, platen.y + (.010 if side == 'left' else -.010), platen.z])
        point[2] += (.020 if axis == 'x' else .030) + TOUCHDOWN_MARGIN_M
        np.testing.assert_allclose(release[:3, 3], point)
        assert choice['table_closed_finger'] == pytest.approx(.030 if axis == 'x' else .020)


def test_scale_grip_keeps_actual_orientation_without_reapplying_pan_clearance():
    from table_regrasp import settled_on_pan, measured_table_setdown
    pan = np.eye(4)
    pan[:3, 3] = [.64, .025, .295]
    table = np.eye(4)
    table[:3, :3] = Rotation.from_euler('z', 95, degrees=True).as_matrix()
    table[:3, 3] = [.345, -.085, .025 + TOUCHDOWN_MARGIN_M]
    held = np.eye(4)
    held[:3, 3] = [.011, -.003, -.005]
    release = pan @ np.linalg.inv(held)
    release[:3, :3] = Rotation.from_euler('z', 3, degrees=True).as_matrix()
    release[:3, 3] += [.002, -.003, .005]
    placement = dict(scale=dict(object_settled=pan), relative=held, table=dict(object_final=table))
    settled = settled_on_pan(placement, release)
    np.testing.assert_allclose(settled[:2], (release @ held)[:2], atol=1e-10)
    np.testing.assert_allclose(settled[2], pan[2])
    placement['scale']['object_settled'] = settled
    closed = release.copy()
    closed[:3, :3] = Rotation.from_euler('xyz', [.4, -.2, 3.1], degrees=True).as_matrix()
    closed[2, 3] -= .0052
    relative, final = measured_table_setdown(placement, closed)
    np.testing.assert_allclose(closed @ relative, settled, atol=1e-10)
    np.testing.assert_allclose(final @ relative, table, atol=1e-10)
    assert (final @ relative)[2, 3] - .025 == pytest.approx(.0005)


def test_longitudinal_table_correction_keeps_center_release_and_height():
    from table_setdown import center_table_release
    target = np.eye(4)
    target[:3, 3] = [.345, -.085, .0255]
    plan = dict(table=dict(object_settled=target, object_final=target), table_relative=np.eye(4), print_axis='y')
    rel, final = center_table_release(plan, 'right', np.eye(4), target)
    np.testing.assert_allclose(final[:3, 3], [.361, -.085, .0255])
    np.testing.assert_allclose(final @ rel, target, atol=1e-9)
    for side, angle in [('left', 0), ('right', 90)]:
        ref = target.copy()
        ref[:3,:3] = Rotation.from_euler('z', angle, degrees=True).as_matrix()
        _, same = center_table_release(plan, side, np.linalg.solve(ref, target), ref)
        np.testing.assert_allclose(same, ref)


@pytest.mark.parametrize('side,yaw,travel', [
    ('left', -10, .2815), ('left', -90, .280),
    ('right', 10, .288), ('right', 90, .2765),
])
def test_table_travel_calibration_uses_actual_approach_only_at_measured_stations(side,yaw,travel):
    from table_setdown import table_travel_bias
    tcp = np.eye(4)
    tcp[:3,:3] = Rotation.from_euler('z',yaw,degrees=True).as_matrix()
    table = [.345, .085 if side=='left' else -.085, 0.]
    for z in (.274925,.2792):
        p = dict(table_point=table, scale=dict(point=[.675,-.038,z]))
        assert table_travel_bias(p,side,tcp)==pytest.approx(min(0., z-travel))
        assert p['scale']['point'][2]==z
    assert table_travel_bias(dict(p,table_point=[.44,0.,0.]),side,tcp)==0.
    assert table_travel_bias(dict(p,scale=dict(point=[.6,.2,.083])),side,tcp)==0.


def test_oblique_y_regrasp_preserves_projected_longitudinal_correction():
    from table_setdown import center_table_release
    target = np.eye(4)
    target[:3, :3] = Rotation.from_euler('z', -18.7, degrees=True).as_matrix()
    target[:3, 3] = [.345, -.085, .0255]
    release = target.copy()
    release[:3, :3] = Rotation.from_euler('z', 15., degrees=True).as_matrix()
    plan = dict(table=dict(object_settled=target, object_final=target), table_relative=np.eye(4), print_axis='y')
    rel, final = center_table_release(plan, 'right', np.linalg.solve(release, target), release)
    np.testing.assert_allclose(final[:3, 3] - release[:3, 3],
                               .016 * np.cos(np.deg2rad(33.7)) * target[:3, 0])
    np.testing.assert_allclose(final @ rel, target, atol=1e-9)


def test_table_pick_races_face_contacts_before_oblique_fallbacks():
    from mtc_printer_pick import _printer_bite_groups
    poses = [np.eye(4) for _ in range(3)]
    poses[0][:3, :3] = Rotation.from_euler('z', 34, degrees=True).as_matrix()
    choices = [dict(index=i) for i in range(len(poses))]
    targets = {i: (0, pose) for i, pose in enumerate(poses)}
    first, rest = _printer_bite_groups(choices, targets, np.eye(4), reorient=True)
    assert first == choices[1:] and rest == choices[:1]
