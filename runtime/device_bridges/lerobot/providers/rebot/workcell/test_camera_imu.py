import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from camera_imu import ImuWindow, gravity_color, refine_table_pose


def reading(up):
    return dict(available=True, sample_count=15, age_ms=10, gyro95_rad_s=.003,
                accel_std_m_s2=.01, accel_m_s2=(-np.asarray(up)*9.81).tolist(),
                motion_to_color=dict(rotation=np.eye(3).ravel().tolist()))


def test_gravity_is_referenced_to_table_not_assumed_level():
    r = Rotation.from_euler('xyz', [170, 9, 20], degrees=True).as_matrix()
    t = np.eye(4); t[:3, :3] = r
    center = np.array([.1, .05, 1.2]); world = np.array([.45, 0, 0])
    g = np.array([.03, -.02, 1.]); g /= np.linalg.norm(g)
    result, report, ref = refine_table_pose(t, center, world, reading(r.T @ g), serial='one')
    np.testing.assert_allclose(result[:3, :3], r, atol=1e-12)
    np.testing.assert_allclose(ref['gravity_up_world'], g, atol=1e-12)
    np.testing.assert_allclose(result[:3, :3] @ center + result[:3, 3], world, atol=1e-12)
    assert not report['imu_used']


def test_relocated_camera_uses_gravity_and_depth_center_without_old_translation():
    true = Rotation.from_euler('xyz', [175, -8, 34], degrees=True).as_matrix()
    noisy = Rotation.from_euler('x', 1, degrees=True).as_matrix() @ true
    t = np.eye(4); t[:3, :3] = noisy; t[:3, 3] = [99, 99, 99]
    center = np.array([.2, -.1, 1.4]); world = np.array([.45, 0, 0])
    result, report, _ = refine_table_pose(t, center, world, reading(true.T @ [0, 0, 1]),
        dict(serial='one', gravity_up_world=[0, 0, 1]), serial='one')
    assert report['imu_used'] and report['imu_depth_difference_deg'] == pytest.approx(1.)
    error = Rotation.from_matrix(result[:3, :3] @ true.T).magnitude()
    assert np.rad2deg(error) == pytest.approx(.2)
    np.testing.assert_allclose(result[:3, :3] @ center + result[:3, 3], world, atol=1e-12)


def test_motion_absence_and_staleness_retain_depth_and_memory_is_bounded():
    window = ImuWindow(dict(rotation=np.eye(3).ravel().tolist()))
    for i in range(1000):window.add(i*10, [0, 0, 9.81], [0, 0, .001])
    assert len(window.samples) == 80
    assert gravity_color(window.summary(10000)) is not None
    assert gravity_color(window.summary(12000)) is None
    imu = reading([0, 0, 1]); imu['gyro95_rad_s'] = .2
    assert gravity_color(imu) is None
    result, report, ref = refine_table_pose(np.eye(4), np.array([0, 0, 1]), [0, 0, 0], None)
    np.testing.assert_array_equal(result[:3, :3], np.eye(3))
    assert not report['imu_used'] and ref is None
