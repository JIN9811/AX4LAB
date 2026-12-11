import sys
import time
from pathlib import Path
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'src/rebot_vr_mock'), str(ROOT/'integrations/isaac_sim')]


def runtime():
    return SimpleNamespace(error=None, physics_pending=False, last_step=time.monotonic(),
                           timeline=SimpleNamespace(is_playing=lambda: True), reserved=set(),
                           limits={f'left_gripper_joint{i}': (0., .05) for i in (1, 2)},
                           target={'left_joint1': .42})


def test_motor_command_uses_existing_calibration_and_updates_both_fingers():
    from gripper_commands import command_position
    from rebot_vr_mock.gripper_width import open_position
    r = runtime()
    command_position(r, 'left', open_position('left')/2)
    assert r.target == pytest.approx({'left_joint1': .42,
                                     'left_gripper_joint1': .025, 'left_gripper_joint2': .025})


@pytest.mark.parametrize('condition', ['paused', 'stale', 'fault', 'pending', 'busy'])
def test_inactive_or_busy_physics_never_accepts_a_gripper_command(condition):
    from gripper_commands import command_position
    r = runtime()
    if condition == 'paused': r.timeline.is_playing = lambda: False
    if condition == 'stale': r.last_step -= 2
    if condition == 'fault': r.error = 'physics fault'
    if condition == 'pending': r.physics_pending = True
    if condition == 'busy': r.reserved.add('left_gripper')
    with pytest.raises(ValueError): command_position(r, 'left', 0.)
    assert r.target == {'left_joint1': .42}


def test_finger_trajectory_preserves_the_physical_single_motor_contract():
    from gripper_commands import validate_trajectory
    names = ['left_gripper_joint2', 'left_gripper_joint1']
    validate_trajectory('left', names, [(0., [.01,.01], []), (1., [.02,.02], [])])
    with pytest.raises(ValueError, match='share one motor'):
        validate_trajectory('left', names, [(0., [.01,.03], [])])
