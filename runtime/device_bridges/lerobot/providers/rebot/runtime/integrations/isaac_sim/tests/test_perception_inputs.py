import sys
import time
from pathlib import Path
import numpy as np
import pytest
sys.path[:0] = [str(Path(__file__).resolve().parents[1]),
               str(Path(__file__).resolve().parents[3]/'src/rebot_vr_mock')]


def test_depth_conversion_uses_optical_z_and_matching_intrinsics():
    from perception_inputs import deproject
    depth = np.array([[.2, .2, np.inf], [.01, .3, .6]], dtype=np.float32)
    xyz, mask = deproject(depth, [100.,0.,1.,0.,100.,0.,0.,0.,1.])
    assert xyz[0,0] == pytest.approx([-.002,0.,.2])
    assert xyz[1,1] == pytest.approx([0.,.003,.3])
    assert mask.tolist() == [[True,True,False],[False,True,False]]


def test_physics_feedback_converts_gripper_units_without_losing_arm_values():
    from perception_inputs import feedback
    from rebot_vr_mock.hardware_observation import positions_to_joints
    now=time.time()
    joints={f'{s}_joint{i}': .1*i for s in ('left','right') for i in range(1,7)}
    joints.update({f'{s}_gripper_joint{i}': .025 for s in ('left','right') for i in (1,2)})
    source=dict(simulation=True,domain=75,timestamp=now,enabled=True,fault=None,
                joints=joints,active=[],hold_requested=False)
    status, actual=feedback(source,now)
    assert status['simulation'] and actual==joints
    for side in ('left','right'):
        names, values=positions_to_joints(side,status['raw'][side])
        assert values==pytest.approx([joints[n] for n in names])
    with pytest.raises(ValueError):feedback(source,now+2)
    with pytest.raises(ValueError):feedback(dict(source,domain=73),now)
