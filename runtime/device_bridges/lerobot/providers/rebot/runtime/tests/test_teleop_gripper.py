"""Regression coverage for native LeRobot, without opening a CAN bus."""
import math

import pytest

from rebot_vr_mock import teleop_gripper as tg
from rebot_vr_mock.gripper_turn_reference import save_turn_samples


def test_negative_multiturn_feedback_keeps_station_opening(tmp_path):
    profile = (-0.8072574734687805, 7.039436472068729)
    reference = -6.313827
    path = tmp_path / 'hardware-sink-status.json'
    save_turn_samples(path, tg.ADAPTER_SERIALS, {'left': dict(
        native_rad=reference, opening_rad=reference - profile[0] + math.tau,
        zero_native_rad=profile[0], open_travel_rad=profile[1])})
    gripper = tg.TeleopGripper('left', profile, path)
    gripper.reset()
    native = -6.312139987945557
    opening = gripper.opening(native)
    assert -math.degrees(opening / gripper.scale) == pytest.approx(-29.852, abs=.01)
    assert gripper.opening(native + math.tau) == pytest.approx(opening)
    for travel in [2., 4., 6., profile[1]]:
        assert gripper.opening(profile[0] + travel) == pytest.approx(travel)
    gripper.save()
    gripper.reset()
    assert gripper.opening(profile[0] + profile[1]) == pytest.approx(profile[1])


def test_station_gripper_requires_matching_adapter(tmp_path, monkeypatch):
    monkeypatch.setattr(tg, 'travel_profile', lambda side: (-.7, 7.))
    channel = tmp_path / 'can1'
    channel.mkdir()
    (channel / 'serial').write_text(tg.ADAPTER_SERIALS['left'])
    assert tg.station_gripper('right', 'can1', tmp_path, tmp_path) is None
    assert tg.station_gripper('left', 'can1', tmp_path, tmp_path).travel == 7.
    assert tg.station_gripper('left', 'can2', tmp_path, tmp_path) is None
