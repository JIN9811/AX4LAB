import pytest

from rebot_vr_mock.bed_visual import BedVisualMotion, BedVisualSamples


def test_one_bad_depth_frame_cannot_move_the_preview():
    samples = BedVisualSamples(("left", "right"))
    assert samples.update({"left": 110., "right": 70.}) == {}
    assert samples.update({"left": 200., "right": 75.}) == {}
    assert samples.update({"left": 111., "right": 80.}) == {"left": 111., "right": 75.}
    assert samples.update({"left": None, "right": 85.}) == {"right": 80.}


def test_visual_moves_between_measurements_and_holds_on_loss():
    motion = BedVisualMotion()
    saved = {"left": 100., "right": 80.}
    assert motion.update(40, saved, {}, 0.) == saved
    first = motion.update(40, saved, {"left": 120.}, .05)
    second = motion.update(40, saved, {"left": 120.}, .10)
    assert 100 < first["left"] < second["left"] < 120
    assert motion.update(40, saved, {}, .15) == second
    assert motion.update(40, saved, {}, 2.) == second
    resumed = motion.update(40, saved, {"left": 145.}, 2.05)
    assert second["left"] < resumed["left"] < 145
    assert first["right"] == second["right"] == resumed["right"] == 80.


def test_saved_bed_changes_animate_without_live_measurements():
    motion = BedVisualMotion()
    motion.update(40, {"left": 100.}, {}, 0.)
    start = motion.update(40, {"left": 140.}, {}, .05)
    assert 100 < start["left"] < 140
    assert motion.update(40, {"left": 140.}, {}, .1)["left"] > start["left"]
    assert motion.update(41, {"left": 95.}, {}, .15)["left"] == pytest.approx(95.)
