from types import SimpleNamespace as NS

import pytest
from grasp_pick import PickMixin
from rebot_vr_mock.gripper_coordinates import motor_to_finger
from rebot_vr_mock.gripper_width import model_span
from rebot_vr_mock.hardware_sink import OutputLease


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('over_open',[True,False])
def test_measured_endpoint_noise_cannot_block_arm_reference(side, over_open):
    limit = motor_to_finger(side, model_span(side) if over_open else 0.)
    measured = limit + (.000007 if over_open else -.000007)
    names = [f'{side}_gripper_joint{i}' for i in (1,2)]
    q = dict.fromkeys(names, measured)
    goals = []
    result = NS(status=4, result=NS(error_code=0))
    sampler = NS(wait_for_server=lambda **_:True,
                 send_goal_async=lambda goal:goals.append(goal) or
                 NS(accepted=True, get_result_async=lambda:result))
    node = NS(side=side, pick_check=lambda:({},q), pick_gripper_model=sampler,
              await_future=lambda future, timeout:future)
    PickMixin.sync_pick_gripper(node)
    assert q == dict.fromkeys(names, measured)
    positions = goals[0].trajectory.points[0].positions
    stamp = goals[0].trajectory.points[0].time_from_start
    assert 0 < stamp.sec + stamp.nanosec / 1e9 <= .05
    assert list(positions) == pytest.approx([limit]*2)
    lease = OutputLease()
    lease.reference({side:[0.]*6+[positions[0]]}, 0., active_sides={side})
    assert side in lease.values


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('accepted,status,code', [(False, 4, 0), (True, 6, -1)])
def test_fast_model_sync_still_requires_successful_acknowledgement(side, accepted, status, code):
    sampler = NS(wait_for_server=lambda **_:True,
        send_goal_async=lambda goal:NS(accepted=accepted,
            get_result_async=lambda:NS(status=status, result=NS(error_code=code))))
    node = NS(side=side, pick_check=lambda:({}, {f'{side}_gripper_joint{i}':.02 for i in (1,2)}),
        pick_gripper_model=sampler, await_future=lambda future,timeout:future)
    with pytest.raises(RuntimeError, match='sync (rejected|failed)'):
        PickMixin.sync_pick_gripper(node)
