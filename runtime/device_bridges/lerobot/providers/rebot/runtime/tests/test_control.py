import math
import numpy as np
import pytest

from rebot_vr_mock.control import Pose, Clutch, InputGuard, Supervisor, JointMap


def pose(x=0, y=0, z=0, quat=(0, 0, 0, 1)):
    return Pose((x, y, z), quat)


def test_clutch_relative_translation_rotation_and_reengage():
    c = Clutch(scale=0.5)
    c.engage(pose(2), pose(0.2, 0.1, 0.3))
    target = c.update(pose(2.1, quat=(0, 0, math.sqrt(0.5), math.sqrt(0.5))))
    assert np.allclose(target.position, (0.25, 0.1, 0.3))
    assert np.allclose(target.quaternion, (0, 0, math.sqrt(0.5), math.sqrt(0.5)))
    c.release()
    assert c.update(pose(10)) is None
    c.engage(pose(10), pose(0.4))
    assert np.allclose(c.update(pose(10)).position, (0.4, 0, 0))


def test_pose_rejects_nan_and_invalid_quaternion():
    with pytest.raises(ValueError):
        pose(float('nan'))
    with pytest.raises(ValueError):
        pose(quat=(0, 0, 0, 0))


def test_source_guard_rejects_replay_future_and_old_packets():
    g = InputGuard(max_age=0.15)
    assert g.accept(1, 10.0, 10.05, True)
    assert not g.accept(1, 10.1, 10.1, True)
    assert not g.accept(2, 9.0, 10.1, True)
    assert not g.accept(3, 11.0, 10.1, True)
    assert not g.accept(4, 10.1, 10.1, False)


def test_supervisor_does_not_use_repeated_servo_commands_as_vr_heartbeat():
    s = Supervisor(input_timeout=0.15)
    s.feedback('left', 1.0)
    s.feedback('right', 1.0)
    s.input('left', 1.0, grip=False, valid=True)
    assert s.request_mode('TELEOP', 1.0)
    s.input('left', 1.01, grip=True, valid=True)
    assert s.allowed('left', 1.02)
    s.feedback('left', 1.17)
    s.feedback('right', 1.17)
    assert not s.allowed('left', 1.17)
    s.input('left', 1.18, grip=True, valid=True)
    assert not s.allowed('left', 1.18)  # release + press required
    s.input('left', 1.19, grip=False, valid=True)
    s.input('left', 1.20, grip=True, valid=True)
    assert s.allowed('left', 1.20)


def test_one_stale_arm_or_collision_latches_global_fault():
    s = Supervisor()
    for side in ('left', 'right'):
        s.feedback(side, 2.0)
        s.input(side, 2.0, grip=False, valid=True)
    assert s.request_mode('TELEOP', 2.0)
    s.input('left', 2.01, grip=True, valid=True)
    s.feedback('left', 2.12)
    assert not s.allowed('left', 2.12)
    assert s.mode == 'FAULT'
    s.feedback('right', 2.13)
    assert not s.request_mode('TELEOP', 2.13)
    assert s.request_mode('HOLD', 2.13)
    s.trip('collision')
    assert s.mode == 'FAULT'


def test_switching_to_plan_requires_release_and_disables_teleop():
    s = Supervisor()
    for side in ('left', 'right'):
        s.feedback(side, 1)
        s.input(side, 1, grip=False, valid=True)
    assert s.request_mode('TELEOP', 1)
    s.input('left', 1, grip=True, valid=True)
    assert not s.request_mode('PLAN', 1)
    s.input('left', 1.01, grip=False, valid=True)
    assert s.request_mode('HOLD', 1.01)
    assert not s.allowed('left', 1.01)


def test_joint_mapping_is_named_bounded_and_not_array_order_dependent():
    m = JointMap(('a', 'b'), ((-1, 1), (-2, 2)))
    assert m.validate(('b', 'a'), (0.4, 0.2)) == (0.2, 0.4)
    for names, values in [(('a','a'), (0,0)), (('a',), (0,)), (('a','b'), (math.nan,0)), (('a','b'), (5,0))]:
        with pytest.raises(ValueError):
            m.validate(names, values)


def test_shared_input_watchdog_accepts_short_gap_then_blocks_until_release():
    s=Supervisor()
    for side in ('left','right'):
        s.feedback(side,1.);s.input(side,1.,grip=False,valid=True)
    assert s.request_mode('TELEOP',1.)
    s.input('left',1.,grip=True,valid=True)
    for side in ('left','right'):s.feedback(side,1.18)
    assert s.allowed('left',1.18)
    for side in ('left','right'):s.feedback(side,1.201)
    assert not s.allowed('left',1.201)
    s.input('left',1.21,grip=True,valid=True)
    assert not s.allowed('left',1.21)
    s.input('left',1.22,grip=False,valid=True)
    s.input('left',1.23,grip=True,valid=True)
    assert s.allowed('left',1.23)
