from rebot_vr_mock.gripper_width import open_position
import numpy as np
import pytest
from rebot_vr_mock.media_core import Frame, FrameHub, Telemetry, build_features, pack_sample, joint_vector


def test_shared_frames_are_atomic_and_consumers_do_not_pop():
    hub = FrameHub()
    rgb = np.zeros((4, 6, 3), np.uint8)
    depth = np.ones((4, 6, 1), np.float32)
    f = Frame(1., rgb, depth)
    hub.put('front', f)
    a, b = hub.snapshot(), hub.snapshot()
    assert a['front'] is b['front'] is f
    assert a['front'].depth.dtype == np.float32


def test_actions_and_states_share_units_and_order():
    names = [f'{s}_joint{i}' for s in ('left','right') for i in range(1,7)]
    state = dict.fromkeys(names, .2)
    state.update(left_gripper_joint1=.03, right_gripper_joint1=.05)
    action = dict.fromkeys(names, .4)
    action.update(left_gripper_motor=open_position('left')*.6, right_gripper_motor=open_position('right'))
    assert joint_vector(state, False)[[6,13]].tolist() == pytest.approx([.03,.05])
    assert joint_vector(action, True)[[6,13]].tolist() == pytest.approx([.03,.05])
    with pytest.raises(ValueError): joint_vector({'left_joint1':float('nan')},False)


def sample_inputs():
    return {'front':Frame(10.,np.zeros((4,6,3),np.uint8),np.ones((4,6,1),np.float32))}, Telemetry(10.,10.,np.zeros(14),np.ones(14),True,'')


def test_stale_missing_and_faulted_samples_rejected():
    frames,t = sample_inputs()
    with pytest.raises(ValueError,match='stale'):pack_sample(frames,t,10.3,['front'])
    with pytest.raises(ValueError,match='missing'):pack_sample({},t,10.01,['front'])
    t.fault='motor fault'
    with pytest.raises(ValueError,match='fault'):pack_sample(frames,t,10.01,['front'])


def test_schema_and_timestamp_match_original_buffers():
    frames,t = sample_inputs()
    frame=pack_sample(frames,t,10.01,['front'])
    assert frame['observation.depth.front'].dtype == np.float32
    assert frame['observation.source_time'].tolist() == [10.,10.,10.]
    features=build_features({'front':{'width':6,'height':4}})
    assert features['observation.depth.front']['info']['is_depth_map']
    assert len(features['action']['names'])==14


@pytest.mark.parametrize('bad',[float('nan'),float('inf'),float('-inf')])
def test_nonfinite_gripper_command_rejected_before_clipping(bad):
    values={f'{s}_joint{i}':0. for s in ('left','right') for i in range(1,7)}
    values.update(left_gripper_motor=bad,right_gripper_motor=1.)
    with pytest.raises(ValueError):joint_vector(values,True)
