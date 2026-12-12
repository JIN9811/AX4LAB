"""Real Placo/official-URDF contract tests; run with the Placo runtime."""
from pathlib import Path
import importlib.util
import numpy as np
import pytest
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(importlib.util.find_spec('placo') is None,
                               reason='run with .runtime/placo/bin/python')

@pytest.fixture
def ik():
    from rebot_vr_mock.placo_ik import PlacoIK
    share = ROOT/'src/rebot_vr_mock'
    urdf, _ = build_model(share/'vendor')
    limits = load_moveit_config(share/'config/seeed')['robot_description_planning']['joint_limits']
    return PlacoIK(urdf, 'left', {name:cfg['max_velocity'] for name,cfg in limits.items()}, .02)


def test_home_translation_makes_progress_without_strict_orientation_veto(ik):
    # Previous solver advanced only ~3 mm towards this world -X 20 mm target.
    feedback = {name:0. for name in ik.joint_names}
    start = ik.forward(feedback)
    goal = start.copy(); goal[0,3] -= .02
    for _ in range(200):
        result = ik.step(feedback,goal)
        assert result is not None
        assert all(abs(result[n]-feedback[n]) <= ik.velocities[n]*ik.dt+1e-6 for n in result)
        feedback.update(result)
    final = ik.forward(feedback)
    assert start[0,3]-final[0,3]>.01
    assert np.linalg.norm(goal[:3,3]-final[:3,3])<.01


def test_step_uses_measured_seed_and_never_moves_other_arm_or_gripper(ik):
    feedback = {name:0. for name in ik.joint_names}
    for side in ('left','right'):
        for i,v in enumerate([.15,1.55,1.35,-1.30,0.,.15],1):
            feedback[f'{side}_joint{i}']=v
    start = ik.forward(feedback);goal=start.copy();goal[2,3]+=.02
    first=ik.step(feedback,goal)
    second=ik.step(feedback,goal)
    assert set(first)=={f'left_joint{i}' for i in range(1,7)}
    assert np.allclose(list(first.values()),list(second.values()),atol=1e-9)
    assert any(abs(first[n]-feedback[n])>1e-5 for n in first)
    assert all(abs(first[n]-feedback[n]) <= ik.velocities[n]*ik.dt+1e-6 for n in first)


def test_invalid_feedback_or_goal_is_rejected(ik):
    feedback={name:0. for name in ik.joint_names};goal=ik.forward(feedback)
    with pytest.raises(ValueError):ik.step(feedback|{'left_joint2':-2.},goal)
    with pytest.raises(ValueError):ik.step(feedback,np.full((4,4),np.nan))
    with pytest.raises(ValueError):ik.step({},goal)


@pytest.mark.parametrize('side,sign',[('left',1),('right',-1)])
def test_home_rotation_cannot_drag_tcp_to_satisfy_orientation(side,sign):
    from scipy.spatial.transform import Rotation as R
    from rebot_vr_mock.placo_ik import PlacoIK
    share=ROOT/'src/rebot_vr_mock';urdf,_=build_model(share/'vendor')
    limits=load_moveit_config(share/'config/seeed')['robot_description_planning']['joint_limits']
    ik=PlacoIK(urdf,side,{n:c['max_velocity'] for n,c in limits.items()},.02)
    q=dict.fromkeys(ik.joint_names,0.);start=ik.forward(q);goal=start.copy()
    goal[:3,:3]=R.from_rotvec([sign*np.radians(5),0,0]).as_matrix()@start[:3,:3]
    peak=0.
    for _ in range(200):
        q.update(ik.step(q,goal));actual=ik.forward(q)
        peak=max(peak,np.linalg.norm(actual[:3,3]-start[:3,3]))
    assert peak<.0005, f'rotation-only request dragged TCP by {peak*1000:.3f} mm'
