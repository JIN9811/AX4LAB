from copy import deepcopy
from pathlib import Path
import pytest
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.planning_home import measured_home_planning
from rebot_vr_mock.planning_smoothing import smooth_ompl


def test_smoothing_runs_before_all_collision_validation_and_leaves_control_unchanged():
    share=Path(__file__).parents[1]/'src/rebot_vr_mock'
    _,config=measured_home_planning('<robot name="test"/>',load_moveit_config(share/'config/seeed'))
    before=deepcopy(config);result=smooth_ompl(config)
    assert config==before
    adapters=result['ompl']['response_adapters']
    assert [x.rsplit('/',1)[-1] for x in adapters]==['AddTimeOptimalParameterization','AddRuckigTrajectorySmoothing','HomeContactValidation','ValidateSolution','DisplayMotionPath']
    assert result['ompl']['request_adapters']==before['ompl']['request_adapters']
    assert result['trajectory_execution']==before['trajectory_execution']
    assert result['moveit_simple_controller_manager']==before['moveit_simple_controller_manager']
    for name,limit in result['robot_description_planning']['joint_limits'].items():
        original=before['robot_description_planning']['joint_limits'][name]
        if 'gripper' in name:assert limit==original
        else:
            assert limit==original|dict(has_jerk_limits=True,max_jerk=5.0)


def test_invalid_jerk_rejected():
    for value in [0,-1,float('nan'),float('inf')]:
        with pytest.raises(ValueError):smooth_ompl({},value)
