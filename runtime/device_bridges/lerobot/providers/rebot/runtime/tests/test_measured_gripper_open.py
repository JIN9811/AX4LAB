import math
import pytest
from rebot_vr_mock import gripper_coordinates as coords
from rebot_vr_mock.planning_gripper import planning_gripper_target, trajectory_target, position_target

@pytest.mark.parametrize("side,degrees", [("left", 403.33), ("right", 384.54)])
def test_measured_open_end_to_end(side, degrees):
    maximum = math.radians(degrees)
    assert planning_gripper_target(True, True, True, False, False, side=side) == maximum
    with pytest.raises(ValueError):
        position_target(maximum + .0001, True, True, False, False, side=side)
    names = [f"{side}_gripper_joint{i}" for i in (1, 2)]
    assert coords.motor_to_finger(side, maximum) == pytest.approx(.05)
    assert trajectory_target(side, names, [.05, .05]) == pytest.approx(maximum)
    zero = math.radians(-46.25244621015515 if side == "left" else -41.12622189842592)
    previous = None
    for deg in (200, 300, 355, 360, degrees, 359, 340, 220, 100, 2, -.1):
        relative = coords.continuous_opening(zero + math.radians(deg), zero, maximum, previous)
        assert relative == pytest.approx(math.radians(deg))
        previous = relative
    with pytest.raises(ValueError):
        coords.continuous_opening(zero + previous + math.pi, zero, maximum, previous)
    with pytest.raises(ValueError):
        coords.continuous_opening(zero + math.radians(5), zero, maximum, None)


@pytest.mark.parametrize("side", ["left", "right"])
def test_open_endpoint_noise_does_not_discard_a_confirmed_encoder_turn(side):
    from rebot_vr_mock.gripper_width import travel_profile
    zero, maximum = travel_profile(side)
    # Observed full-open endpoint can exceed the command by 3.3 degrees.
    # The nominal command limit must not turn measured 388 degrees into 28.
    measured = maximum + math.radians(3.3)
    assert coords.continuous_opening(zero + measured, zero, maximum, maximum) == pytest.approx(measured)
    with pytest.raises(ValueError, match="turn unresolved"):
        coords.continuous_opening(zero + measured, zero, maximum, None)


@pytest.mark.parametrize('side', ['left', 'right'])
def test_continuous_feedback_keeps_negative_and_over_open_samples(side):
    from rebot_vr_mock.gripper_width import travel_profile
    zero, maximum = travel_profile(side)
    previous = 0.
    for measured in (-.01, -.08, -.15, .1, 1., 3., 5., maximum, maximum + .15):
        previous = coords.continuous_opening(zero + measured, zero, maximum, previous)
        assert previous == pytest.approx(measured)
