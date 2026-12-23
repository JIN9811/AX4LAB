import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from camera_consensus import camera_consensus


def camera(x, yaw):
    t = np.eye(4)
    t[:3, :3] = Rotation.from_euler('z', yaw, degrees=True).as_matrix()
    t[:3, 3] = [x, -.05, 1.2]
    return dict(world_from_color=t.tolist())


def test_moved_camera_burst_discards_bad_edge_fit_and_uses_one_rigid_frame():
    # Camera is in its NEW location. No previous-session transform is a seed.
    samples = [camera(.3998, 4.427), camera(.3945, 4.862),
               camera(.3935, 4.646), camera(.3915, .714)]
    t, evidence = camera_consensus(samples)
    assert evidence['accepted_indices'] == [0, 1, 2]
    assert evidence['rejected_indices'] == [3]
    assert t[0, 3] == pytest.approx(.3945)
    assert Rotation.from_matrix(t[:3, :3]).as_euler('xyz', degrees=True)[2] == pytest.approx(4.645, abs=.002)
    np.testing.assert_allclose(t[:3, :3].T @ t[:3, :3], np.eye(3), atol=1e-12)


def test_no_consensus_during_camera_motion_does_not_mix_clouds():
    with pytest.raises(ValueError, match='camera'):
        camera_consensus([camera(.4, 0), camera(.5, 5), camera(.6, 10), camera(.7, 15)])


def test_another_camera_location_needs_no_old_pose_and_supports_all_stable_frames():
    t, evidence = camera_consensus([camera(.62, 30), camera(.621, 30.1), camera(.619, 29.9)])
    assert evidence['accepted_indices'] == [0, 1, 2]
    assert t[0, 3] == pytest.approx(.62)


def test_stationary_color_frames_can_reuse_consensus_but_moved_frames_cannot():
    import cv2
    from camera_consensus import StationaryView
    rng = np.random.default_rng(17)
    gray = cv2.GaussianBlur(rng.integers(0, 256, (280, 420), dtype=np.uint8), (3, 3), 0)
    rgb = np.repeat(gray[..., None], 3, axis=2)
    view = StationaryView(rgb)
    stable = view.check(rgb)
    assert stable['accepted'] and stable['flow90_px'] < .01
    moved = cv2.warpAffine(rgb, np.float32([[1, 0, 8], [0, 1, 3]]), (420, 280))
    assert not view.check(moved)['accepted']
    assert not StationaryView(np.zeros_like(rgb)).check(rgb)['accepted']
