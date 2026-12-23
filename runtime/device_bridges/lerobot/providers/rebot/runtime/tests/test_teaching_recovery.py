"""Teaching fault transitions retain each motor's last transmitted support."""
from types import SimpleNamespace as NS

import pytest

from test_no_bulk_release import node, tick, assert_no_release
from test_teaching_sink import ready, advance
from test_release_hold import vr


def transmitted_support(reader):
    result = []
    for measured, motor in zip(reader.q[:6], reader.motors[:6]):
        target, velocity, kp, kd, feedforward = motor.calls[-1][1]
        result.append(kp * (target - measured) + feedforward)
    return result


@pytest.mark.parametrize('node', [
    {'preserve_planning_support': True, 'gravity_compensation': True},
], indirect=True)
def test_partial_teaching_send_restores_each_joints_actual_support(node, monkeypatch):
    n = node
    ready(n, monkeypatch)
    reader = n.readers['left']
    n.sessions['left'].target = [q + .1 for q in reader.q[:6]]
    tick(n)
    assert n.teach('left', NS(data=True), NS()).success
    tick(n)
    advance(n)
    reader.q[0]+=.01;tick(n)
    assert n.teaching['left'].motion=='FOLLOW'
    n.teaching['left'].motion_started -= .25

    original_send = reader.motors[2].send_mit

    def fail(*args):
        raise OSError('CAN send failed before motor 3 command')

    monkeypatch.setattr(reader.motors[2], 'send_mit', fail)
    tick(n)
    assert n.fault and n.teaching['left'].engaged
    support = transmitted_support(reader)
    # Motors 1-2 accepted the intermediate gains; motors 3-6 kept the old ones.
    assert reader.motors[0].calls[-1][1][2] < 50.
    assert reader.motors[2].calls[-1][1][2] == 150.

    monkeypatch.setattr(reader.motors[2], 'send_mit', original_send)
    tick(n)
    assert transmitted_support(reader) == pytest.approx(support)
    assert_no_release(n)


@pytest.mark.parametrize('node', [
    {'preserve_planning_support': True, 'gravity_compensation': True},
], indirect=True)
def test_exit_does_not_report_hold_before_final_commands_are_sent(node, monkeypatch):
    n = node
    ready(n, monkeypatch)
    assert n.teach('left', NS(data=True), NS()).success
    tick(n)
    advance(n)
    assert n.teaching['left'].phase == 'ACTIVE'
    assert n.teach('left', NS(data=False), NS()).success
    tick(n)
    n.teaching['left'].started -= .6

    def fail(*args):
        raise OSError('CAN send failed before final HOLD command')

    monkeypatch.setattr(n.readers['left'].motors[0], 'send_mit', fail)
    tick(n)
    assert n.fault
    assert n.teaching['left'].engaged
    assert n.teaching['left'].phase != 'HOLD'
    assert_no_release(n)


@pytest.mark.parametrize('node', [
    {'preserve_planning_support': True, 'gravity_compensation': True},
], indirect=True)
def test_teaching_preserves_loaded_gripper_support_on_both_arms(node, monkeypatch):
    n = node
    ready(n, monkeypatch)
    for side in ('left', 'right'):
        assert n.planning_finger(side, NS(data=False), NS()).success
    tick(n)
    targets = {side: n.grippers[side].target for side in ('left', 'right')}
    torques = {side: n.readers[side].motors[6].calls[-1][1][4]
               for side in ('left', 'right')}
    assert all(torque < 0. for torque in torques.values())

    assert n.teach('left', NS(data=True), NS()).success
    tick(n)
    for side in ('left', 'right'):
        assert n.grippers[side].target == targets[side]
        assert n.readers[side].motors[6].calls[-1][1][4] == pytest.approx(torques[side])
    assert_no_release(n)


@pytest.mark.parametrize('node', [
    {'preserve_planning_support': True, 'gravity_compensation': True},
], indirect=True)
@pytest.mark.parametrize('api', ['boolean', 'position'])
def test_gripper_requests_during_rearm_cannot_queue_motion(node, monkeypatch, api):
    n = node
    ready(n, monkeypatch)
    assert n.teach('left', NS(data=True), NS()).success
    tick(n)
    advance(n)
    assert n.teach('left', NS(data=False), NS()).success
    tick(n)
    advance(n)
    assert n.teaching_rearm and not n.hold_requested
    target = n.grippers['left'].target

    if api == 'boolean':
        response = n.planning_finger('left', NS(data=False), NS())
        assert not response.success
    else:
        from rcl_interfaces.msg import ParameterType
        request = NS(parameters=[NS(name='motor_radians', value=NS(
            type=ParameterType.PARAMETER_DOUBLE, double_value=0.))])
        response = n.planning_finger_position('left', request, NS())
        assert not response.results[0].successful
    assert 'left' not in n.planning_gripper_targets
    vr(n, allowed=False)
    tick(n)
    assert n.grippers['left'].target == target
    assert_no_release(n)
