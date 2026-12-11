from pathlib import Path
import yaml
from rebot_vr_mock.moveit_config import load_moveit_config, load_ros2_controllers

CONFIG = Path(__file__).parents[1] / 'src/rebot_vr_mock/config/seeed'


def test_joint_limits_follow_official_rs_values():
    cfg = load_moveit_config(CONFIG)
    original = yaml.safe_load((CONFIG/'joint_limits_rs.yaml').read_text())
    for side in ('left', 'right'):
        for name, limits in original['joint_limits'].items():
            got = cfg['robot_description_planning']['joint_limits'][side+'_'+name]
            assert got['max_acceleration'] == limits['max_acceleration']
            assert got['max_velocity'] == limits['max_velocity']
        ik = cfg['robot_description_kinematics'][side+'_arm']
        assert ik['kinematics_solver'] == 'rebot_pinocchio_kinematics/PinocchioIK'
        assert ik['kinematics_solver_timeout'] == .05
        assert ik['kinematics_solver_search_resolution'] == .005
        assert ik['position_only_ik'] is False


def test_official_planning_adapters_and_prefixed_groups_are_loaded():
    cfg = load_moveit_config(CONFIG)
    official = yaml.safe_load((CONFIG/'ompl_planning.yaml').read_text())
    assert cfg['ompl']['request_adapters'] == official['request_adapters']
    assert cfg['ompl']['response_adapters'] == official['response_adapters']
    for side in ('left', 'right'):
        group = cfg['ompl'][side+'_arm']
        assert group['projection_evaluator'] == f'joints({side}_joint1,{side}_joint2)'
        assert group['longest_valid_segment_fraction'] == official['arm']['longest_valid_segment_fraction']


def test_ros2_controller_options_are_copied_with_only_names_prefixed():
    got = load_ros2_controllers(CONFIG)
    original = yaml.safe_load((CONFIG/'ros2_controllers_rs.yaml').read_text())
    assert got['controller_manager']['ros__parameters']['update_rate'] == original['controller_manager']['ros__parameters']['update_rate']
    for side in ('left', 'right'):
        for source, dest in (('rebotarm_controller', side+'_arm_controller'), ('gripper_controller', side+'_gripper_controller')):
            expected = original[source]['ros__parameters'].copy()
            expected['joints'] = [side+'_'+j for j in expected['joints']]
            assert got[dest]['ros__parameters'] == expected
