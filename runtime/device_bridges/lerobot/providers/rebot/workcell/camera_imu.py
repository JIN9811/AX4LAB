"""Bounded D555 IMU samples and table-referenced tilt correction.

The table fixes position and heading; gravity only refines tilt. The first
RGB-D table fit records gravity in the table frame, so a non-level bench (or
IMU mounting offset) is not silently treated as world Z. No device calibration
or camera intrinsics are written.
"""
from collections import deque
import numpy as np


class ImuWindow:
    def __init__(self, extrinsics):
        self.extrinsics = extrinsics
        self.samples = deque(maxlen=80)

    def add(self, timestamp_ms, accel, gyro):
        value = np.r_[timestamp_ms, accel, gyro].astype(float)
        if np.isfinite(value).all():
            self.samples.append(value)

    def summary(self, timestamp_ms):
        samples = np.asarray(self.samples)
        if not len(samples):
            return dict(available=False, reason='No motion samples')
        samples = samples[(timestamp_ms-samples[:, 0] >= -50) &
                          (timestamp_ms-samples[:, 0] <= 500)]
        if not len(samples):
            return dict(available=False, reason='No recent motion samples')
        return dict(available=True, sample_count=len(samples),
                    age_ms=float(abs(timestamp_ms-samples[-1, 0])),
                    accel_m_s2=np.median(samples[:, 1:4], axis=0).tolist(),
                    accel_std_m_s2=float(np.linalg.norm(np.std(samples[:, 1:4], axis=0))),
                    gyro_rad_s=np.median(samples[:, 4:7], axis=0).tolist(),
                    gyro95_rad_s=float(np.quantile(np.linalg.norm(samples[:, 4:7], axis=1), .95)),
                    motion_to_color=self.extrinsics)


def gravity_color(imu):
    if not imu or not imu.get('available'):
        return None
    if (imu.get('sample_count', 0) < 6 or imu.get('age_ms', 1e9) > 250 or
            imu.get('gyro95_rad_s', 1.) > .05 or imu.get('accel_std_m_s2', 1.) > .25):
        return None
    accel = np.asarray(imu['accel_m_s2'], float)
    rotation = np.asarray(imu['motion_to_color']['rotation'], float).reshape(3, 3)
    if not np.isfinite(accel).all() or not 8.8 < np.linalg.norm(accel) < 10.8:
        return None
    # rs2_extrinsics.rotation is column-major; row-vector multiplication here
    # follows the same convention as camera_cloud's depth-to-color transform.
    up = -accel @ rotation
    return up / np.linalg.norm(up)


def refine_table_pose(transform, center_camera, center_world, imu, reference=None, *, serial=''):
    # The SDK capture environment only needs numpy/ImuWindow. SciPy belongs to
    # the separate numeric worker, not the camera process.
    from scipy.spatial.transform import Rotation
    result = np.asarray(transform, float).copy()
    up = gravity_color(imu)
    report = dict(method='table_center_depth_and_edges', imu_used=False)
    new_reference = None
    if up is not None:
        observed = result[:3, :3] @ up
        if reference and reference.get('serial') == serial:
            expected = np.asarray(reference['gravity_up_world'], float)
            expected /= np.linalg.norm(expected)
            angle = float(np.rad2deg(np.arccos(np.clip(observed @ expected, -1, 1))))
            report['imu_depth_difference_deg'] = angle
            if angle <= 5.:
                cross = np.cross(observed, expected)
                length = np.linalg.norm(cross)
                rotvec = cross / length * np.deg2rad(angle) if length > 1e-12 else np.zeros(3)
                # A complementary correction retains a depth contribution. Yaw
                # still comes from the observed table edge, not gyro integration.
                result[:3, :3] = Rotation.from_rotvec(.8 * rotvec).as_matrix() @ result[:3, :3]
                report.update(method='table_center_depth_edges_imu', imu_used=True)
            else:
                report['imu_reason'] = 'Gravity and depth disagree; retained fresh depth orientation'
        else:
            new_reference = dict(schema='ax4lab.camera-gravity-reference.v1', serial=serial,
                                 gravity_up_world=observed.tolist(), source='observed_table_depth_plane')
            report['imu_reason'] = 'Initialized gravity in the observed table frame'
    else:
        report['imu_reason'] = 'Motion samples absent, stale, or moving; used depth plane'
    # Always rotate around the observed table center, never the camera origin.
    result[:3, 3] = np.asarray(center_world) - result[:3, :3] @ center_camera
    report.update(center_world_m=np.asarray(center_world).tolist(),
                  center_camera_m=np.asarray(center_camera).tolist(),
                  center_depth_m=float(center_camera[2]))
    return result, report, new_reference
