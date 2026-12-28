import numpy as np
from d555_specimen_tracker import D555_TOPIC, Registration, PreviewPoints


def test_registration_reuses_stable_pose_and_requires_second_fit_for_large_change():
    registration = Registration()
    original = np.eye(4)
    registration.observe(original)
    assert registration.ready
    noisy = original.copy()
    noisy[0,3] += .002
    registration.observe(noisy)
    np.testing.assert_array_equal(registration.transform, original)
    shifted = original.copy()
    shifted[0,3] += .02
    registration.observe(shifted)
    assert not registration.ready
    registration.observe(None)
    assert not registration.ready
    registration.observe(shifted)
    assert not registration.ready
    registration.observe(shifted)
    assert registration.ready
    np.testing.assert_array_equal(registration.transform, shifted)


def test_display_smooths_noise_snaps_to_a_move_and_clears_on_loss():
    view = PreviewPoints()
    xyz = np.ones((20,3))
    cloud = lambda points: {'table': points}
    np.testing.assert_array_equal(view.update(cloud(xyz))['table'], xyz)
    noise = xyz + [.003,0,0]
    displayed = view.update(cloud(noise))['table']
    assert np.isclose(np.median(displayed[:,0]), 1.00105)
    np.testing.assert_array_equal(noise, xyz + [.003,0,0])
    moved = xyz + [.025,0,0]
    np.testing.assert_array_equal(view.update(cloud(moved))['table'], moved)
    assert view.update({}) == {}
    np.testing.assert_array_equal(view.update(cloud(noise))['table'], noise)


def test_d555_display_has_its_own_topic():
    from pathlib import Path
    import yaml
    config = Path(__file__).resolve().parents[1]/'config/grasp-search.rviz'
    topics = [d.get('Topic', {}).get('Value') for d in yaml.safe_load(config.read_text())['Visualization Manager']['Displays']]
    assert D555_TOPIC != '/grasp_search/markers'
    assert D555_TOPIC in topics and '/grasp_search/markers' in topics


def test_camera_handoff_drops_old_centroid_even_if_it_missed_the_held_frame():
    preview = PreviewPoints()
    old = np.ones((6,3))
    new = old + [.003,0,0]
    preview.update({'utm_platen': old},epoch="previous")
    result=preview.update({'utm_platen': new},epoch="next")
    np.testing.assert_array_equal(result['utm_platen'],new)


def test_registration_corrects_sustained_drift_without_following_noise():
    registration = Registration()
    base = np.eye(4)
    registration.observe(base)
    positive, negative = base.copy(), base.copy()
    positive[0, 3], negative[0, 3] = .003, -.003
    for frame in (positive, negative, positive, positive):
        registration.observe(frame)
        assert registration.ready and registration.transform is base
    registration.observe(positive)
    assert registration.transform is positive and registration.shift_mm == 3
    assert registration.updates == 1
