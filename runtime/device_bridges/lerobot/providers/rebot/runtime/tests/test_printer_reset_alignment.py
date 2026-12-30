"""Bed-local placement limits and a real near-wall withdrawal."""
import numpy as np
from rebot_vr_mock.grasp_search import Region
from printer_clearance import guide_clearances
from printer_graspnet import observation_support_alignment


def test_housing_sweep_uses_bed_axes_not_finger_width():
    bed = Region(.798664, -.334445, -1.579434, .256, surface='printer_right')
    near = np.array([[.95770,-.086,.27462,.8206],[.08267,.99629,.02371,-.37317],
                     [-.27564,0,.96126,.30505],[0,0,0,1]])
    centered = near.copy()
    centered[:2,3] -= .036 * bed.rotation()[:,0]
    blocked, clear = guide_clearances([near, centered], bed)
    assert blocked < -.015 and clear > .01


def test_shallow_tilt_with_positive_center_bias_exposes_bed():
    x, y = np.mgrid[-.1:.1:80j, -.1:.1:80j]
    xyz = np.stack([x, y, .00482 + .031*x],axis=-1)
    fix, _ = observation_support_alignment(xyz, np.ones_like(x,bool), np.eye(4), np.eye(4))
    corrected = xyz @ fix[:3,:3].T + fix[:3,3]
    np.testing.assert_allclose(corrected[:,:,2],0,atol=1e-6)


def test_bed_release_trim_is_local_to_left_bed_only(monkeypatch):
    import mtc_bed_place as placement
    monkeypatch.setattr(placement, 'disk_offset', lambda *args: (30., 0.))
    for side, trim in (('left', -10.), ('right', 0.)):
        bed = Region(.81, .285, -1.58, .256, surface='printer_' + side, z=.277)
        choices, plans = placement.bed_candidates(
            np.eye(4), np.eye(4), np.full(3, .05), bed, .025, 30., seed='sample')
        for item in plans.values():
            sample = item['sample']
            np.testing.assert_allclose(sample['offset_mm'], [10., 0.])
            np.testing.assert_allclose(sample['commanded_offset_mm'], [10.+trim, 0.])
            actual = bed.rotation().T @ (item['point'][:2]-[bed.x, bed.y])
            np.testing.assert_allclose(actual * 1000., [10.+trim, 0.], atol=1e-10)
            assert item['point'][2] == bed.z
        assert np.min(guide_clearances([c['place'] for c in choices], bed)) >= 0.


def test_no_clear_bed_heading_rejects_only_this_grasp(monkeypatch):
    import pytest
    import mtc_bed_place as placement
    monkeypatch.setattr(placement, 'disk_offset', lambda *args: (0., 0.))
    bed = Region(.81, .285, -1.58, .256, surface='printer_left', z=.277)
    c = np.sqrt(.5)
    diagonal = np.array([[c, -c, 0., 0.], [c, c, 0., 0.], [0., 0., 1., 0.], [0., 0., 0., 1.]])
    def candidates(relative):
        return placement.bed_candidates(relative, np.eye(4), np.full(3, .05), bed, .025, 30., seed='same')
    with pytest.raises(RuntimeError, match='^MTC planning failed: .*printer guides'):
        candidates(diagonal)
    valid, plans = candidates(np.eye(4))
    assert valid and all(p['sample']['index'] == 0 for p in plans.values())


def test_reset_is_aligned_outside_posts_before_descending():
    from mtc_bed_place import bed_candidates
    from grasp_search_surfaces import BED_CENTER_Y
    for side, yaw in (('left', -1.54928), ('right', -1.579434)):
        bed = Region(.80969, .28467 if side == 'left' else -.334445, yaw,
                     .256, surface='printer_' + side, z=.277125, depth=.256)
        choices, _ = bed_candidates(np.eye(4), np.eye(4), np.full(3, .05), bed,
                                    .025, 30., seed='test', sample_index=6)
        for c in choices:
            a, b, d = c['carry'], c['hover'], c['place']
            np.testing.assert_allclose(a[:3, :3], b[:3, :3])
            np.testing.assert_allclose(b[:3, :3], d[:3, :3])
            uv = bed.rotation().T @ (a[:2, 3] - [bed.x, bed.y])
            np.testing.assert_allclose(uv[1] + BED_CENTER_Y, -.340)
            assert a[2, 3] == b[2, 3] > d[2, 3]
            np.testing.assert_allclose(b[:2, 3], d[:2, 3])
            np.testing.assert_allclose(c['retreat'], b)
            np.testing.assert_allclose(c['exit'], a)
            np.testing.assert_allclose((b[:2, 3] - a[:2, 3]) @ bed.rotation()[:, 0], 0, atol=1e-12)
            assert guide_clearances(np.linspace(a, b, 48), bed).min() >= 0
