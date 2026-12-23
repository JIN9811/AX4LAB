import numpy as np
from scipy.spatial.transform import Rotation

from printer_entrance_registration import register_entrance


def mouth_frame(*, one_side=False, shift=(.018, -.016), yaw=3.):
    z, x = np.meshgrid(np.linspace(.20, .36, 90), np.linspace(.163, .195, 28), indexing='ij')
    right = np.dstack((x, np.full_like(x, -.203), z))
    left = right.copy(); left[..., 0] *= -1
    points = np.concatenate((left, right), axis=1)
    # Nominal camera geometry has a rigid XY/yaw error.
    error = np.eye(4)
    error[:3, :3] = Rotation.from_euler('z', yaw, degrees=True).as_matrix()
    error[:2, 3] = shift
    raw = points @ error[:3, :3].T + error[:3, 3]
    valid = np.ones(raw.shape[:2], bool)
    if one_side: valid[:, :28] = False
    return points, raw, valid, error


def test_bilateral_mouth_recovers_rigid_xy_yaw_without_scaling_or_z_change():
    points, raw, valid, error = mouth_frame()
    correction, result = register_entrance(raw, valid, np.eye(4), np.eye(4), .14)
    assert result['accepted'], result
    restored = raw @ correction[:3, :3].T + correction[:3, 3]
    np.testing.assert_allclose(restored, points, atol=.001)
    np.testing.assert_allclose(correction @ error, np.eye(4), atol=.001)
    assert result['observed_dof'] == ['x', 'y', 'yaw']
    assert np.isclose(np.linalg.det(correction[:3, :3]), 1.)
    assert correction[2, 3] == 0.


def test_one_side_or_short_opposite_patch_still_corrects_observed_depth():
    _, raw, valid, _ = mouth_frame(one_side=True, yaw=0.)
    correction, result = register_entrance(raw, valid, np.eye(4), np.eye(4), .14)
    assert result['accepted']
    assert result['observed_dof'] == ['y']
    assert result['unobserved_dof'] == ['x', 'yaw']
    np.testing.assert_allclose(correction[:3, 3], [0., .016, 0.])
    np.testing.assert_array_equal(correction[:3, :3], np.eye(3))
    _, raw, valid, _ = mouth_frame(yaw=0.)
    valid[15:, :28] = False
    correction, result = register_entrance(raw, valid, np.eye(4), np.eye(4), .14)
    assert result['accepted'] and result['observed_dof'] == ['y']
    np.testing.assert_allclose(correction[:3, 3], [0., .016, 0.])
    valid[:] = False
    correction, result = register_entrance(raw, valid, np.eye(4), np.eye(4), .14)
    assert not result['accepted']
    np.testing.assert_array_equal(correction, np.eye(4))


def test_inner_posts_are_not_mistaken_for_outer_mouth():
    _, raw, valid, _ = mouth_frame(shift=(0., 0.), yaw=0.)
    raw[..., 1] = -.175
    correction, result = register_entrance(raw, valid, np.eye(4), np.eye(4), .14)
    assert not result['accepted']
    np.testing.assert_array_equal(correction, np.eye(4))


def test_body_frame_rotation_transports_the_same_correction_to_world():
    points, raw, valid, _ = mouth_frame()
    body = np.eye(4)
    body[:3, :3] = Rotation.from_euler('z', -90, degrees=True).as_matrix()
    body[:3, 3] = [.85, -.3, .19]
    correction, result = register_entrance(raw, valid, body, body, .14)
    assert result['accepted'], result
    world = raw @ body[:3, :3].T + body[:3, 3]
    corrected = world @ correction[:3, :3].T + correction[:3, 3]
    np.testing.assert_allclose(corrected, points @ body[:3, :3].T + body[:3, 3], atol=.001)


def test_saved_left_mouth_registers_fully_and_cropped_right_mouth_partially(tmp_path):
    import json
    from pathlib import Path
    from printer_graspnet import prepare
    from rebot_vr_mock.grasp_geometry import grasp_targets
    fixtures = Path(__file__).parent / 'fixtures/printer_rgbd'
    for side in ('left', 'right'):
        folder = tmp_path/side; folder.mkdir()
        fixture = json.loads((fixtures/('entrance_'+side+'.json')).read_text())
        raw_meta = fixture['metadata']
        (folder/'metadata.json').write_text(json.dumps(raw_meta))
        with np.load(fixtures/('entrance_'+side+'.npz')) as data:
            np.savez(folder/'rgbd.npz', **dict(data))
        mask, camera, detection = prepare(folder, fixture['layout'], fixture['measurement'], 'printer_'+side)
        registration = detection['table_registration']
        assert registration['entrance']['accepted'], registration['entrance']
        assert registration['unobserved_dof'] == ([] if side == 'left' else ['x', 'yaw'])
        # Segmenter, saved YOLO/FP metadata and GraspNet candidates share a frame.
        registered = json.loads((folder/'registered-metadata.json').read_text())
        np.testing.assert_allclose(registered['world_camera'], camera)
        correction = np.array(registration['world_correction'])
        nominal = np.array(raw_meta['world_camera'])
        np.testing.assert_allclose(camera, correction @ nominal)
        grasp = np.zeros(17); grasp[1] = .04; grasp[3] = .02
        grasp[4:13] = np.eye(3).ravel(); grasp[13:16] = [.01, .02, .28]
        a, _ = grasp_targets(grasp, nominal, .08)
        b, _ = grasp_targets(grasp, camera, .08)
        np.testing.assert_allclose(b, correction @ a)
        np.testing.assert_allclose(prepare(folder, fixture['layout'], fixture['measurement'], 'printer_'+side)[1], camera)
        assert json.loads((folder/'metadata.json').read_text()) == raw_meta
        assert mask.sum() > 450
