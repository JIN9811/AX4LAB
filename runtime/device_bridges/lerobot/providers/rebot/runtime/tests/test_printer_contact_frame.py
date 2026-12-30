"""Reproduce a cropped X2D mouth and the cloud-to-robot transform direction."""
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from printer_contact_frame import contact_body, record_frame
from printer_entrance_registration import register_entrance
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS


def planar(x, y, yaw):
    matrix = np.eye(4)
    matrix[:3, :3] = Rotation.from_euler('z', yaw, degrees=True).as_matrix()
    matrix[:2, 3] = x, y
    return matrix


def cropped_mouth(width=.326):
    sides = []
    for sign, low in ((-1, .145), (1, .265)):
        z, d = np.meshgrid(np.linspace(low, low+.085, 50), np.linspace(0., .024, 18), indexing='ij')
        front = np.dstack((sign*(width/2+d), np.full_like(d, -.203), z))
        wall = np.dstack((np.full_like(d, sign*width/2), -.203+d, z))
        sides.extend((front, wall))
    return np.concatenate(sides, axis=1)


@pytest.mark.parametrize('side', ['left','right'])
def test_independent_wall_bands_drive_authored_points_once(tmp_path, side):
    printer = 'printer_'+side
    body = planar(.845, -.34, -90.5)
    arm_body = body @ planar(-.033, -.020, 2.3)
    points = cropped_mouth()
    _, fit = register_entrance(points, np.ones(points.shape[:2], bool), arm_body, body, .082)
    assert fit['method'] == 'printer_bilateral_returns_v1'
    assert fit['shared_height_bins'] == 0
    assert fit['opening_width_m'] == pytest.approx(.326)
    entity = dict(id=printer, world_transform=body.tolist())
    layout = dict(revision=42, bed_revision=180, entities=[entity])
    meta = dict(side=side, serial=CAMERA_SERIALS[side], frame_received_time=123.)
    shot = record_frame(tmp_path, layout, printer, meta, fit)
    current = contact_body(tmp_path, layout, printer, side, capture=shot)
    np.testing.assert_allclose(current, arm_body, atol=1.e-6)
    assert entity['world_transform'] == body.tolist()
    def cached(scene):
        return contact_body(tmp_path, scene, printer, side, standalone=True)
    np.testing.assert_allclose(cached(dict(layout, bed_revision=181)), arm_body, atol=1.e-6)
    assert cached(dict(layout, revision=43)) is None
    assert contact_body(tmp_path, layout, printer, side) is None
    assert contact_body(tmp_path, layout, printer, side, capture=dict(shot, serial='other')) is None
    record_frame(tmp_path, layout, printer, meta, dict(accepted=True, observed_dof=['y']))
    assert cached(layout) is None


def test_wrong_width_with_nonoverlapping_fronts_does_not_invent_lateral_pose():
    points = cropped_mouth(.292)
    _, fit = register_entrance(points, np.ones(points.shape[:2], bool), np.eye(4), np.eye(4), .082)
    assert fit['observed_dof'] == ['y']


@pytest.mark.parametrize('side', ['left', 'right'])
def test_one_wall_keeps_full_camera_fit_in_the_live_printer_frame(tmp_path, side):
    printer = 'printer_' + side
    body = planar(.846, -.335, -90.5)
    entity = dict(id=printer, source='d555_icp', world_transform=body.tolist())
    scene = dict(revision=69, entities=[entity])
    meta = dict(side=side, serial=CAMERA_SERIALS[side], frame_received_time=123.)
    local = planar(.032, .016, -1.8)
    full = dict(accepted=True, observed_dof=['x','y','yaw'],
                world_correction=(body @ local @ np.linalg.inv(body)).tolist())
    record_frame(tmp_path, scene, printer, meta, full)
    partial = dict(accepted=True, observed_dof=['y'],
                   world_correction=(body @ planar(0.,.011,0.) @ np.linalg.inv(body)).tolist())
    frame = record_frame(tmp_path, scene, printer, meta, partial)
    assert frame['entrance']['retained_dof'] == ['x', 'yaw']
    expected = body @ np.linalg.inv(planar(.032, .011, -1.8))
    np.testing.assert_allclose(contact_body(tmp_path, scene, printer, side, capture=frame), expected, atol=1e-9)
    moved = planar(.831, -.321, -89.)
    revision = dict(revision=70, entities=[dict(entity, world_transform=moved.tolist())])
    np.testing.assert_allclose(contact_body(tmp_path, revision, printer, side, standalone=True),
                               moved @ np.linalg.inv(local), atol=1e-9)
    assert contact_body(tmp_path, revision, printer, side, capture=frame) is None
