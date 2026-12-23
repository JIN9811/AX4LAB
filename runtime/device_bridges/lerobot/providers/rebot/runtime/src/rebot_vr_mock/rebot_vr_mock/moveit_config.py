"""Prefix pinned Seeed RS MoveIt settings and apply documented mock overrides."""
from copy import deepcopy
from pathlib import Path
import yaml


def load_moveit_config(directory):
    directory = Path(directory)
    original_ik = yaml.safe_load((directory/'kinematics.yaml').read_text())['arm']
    original_limits = yaml.safe_load((directory/'joint_limits_rs.yaml').read_text())
    limits = deepcopy(original_limits)
    limits['joint_limits'] = {}
    kinematics = {}
    for side in ('left', 'right'):
        kinematics[side+'_arm'] = deepcopy(original_ik)
        kinematics[side+'_arm']['kinematics_solver'] = 'rebot_pinocchio_kinematics/PinocchioIK'
        for name, joint in original_limits['joint_limits'].items():
            entry = deepcopy(joint)
            limits['joint_limits'][side+'_'+name] = entry
    ompl = yaml.safe_load((directory/'ompl_planning.yaml').read_text())
    arm = ompl.pop('arm')
    for side in ('left', 'right'):
        group = deepcopy(arm)
        group['projection_evaluator'] = group['projection_evaluator'].replace('joint1', side+'_joint1').replace('joint2', side+'_joint2')
        ompl[side+'_arm'] = group
    original = yaml.safe_load((directory/'moveit_controllers_rs.yaml').read_text())
    manager = original['moveit_simple_controller_manager']
    mapped = {'controller_names': []}
    for side in ('left', 'right'):
        for old, new in (('rebotarm_controller', side+'_arm_controller'), ('gripper_controller', side+'_gripper_controller')):
            entry = deepcopy(manager[old])
            entry['joints'] = [side+'_'+j for j in entry['joints']]
            mapped[new] = entry
            mapped['controller_names'].append(new)
    return {'robot_description_kinematics': kinematics, 'robot_description_planning': limits,
            'ompl': ompl, 'moveit_controller_manager': original['moveit_controller_manager'],
            'moveit_simple_controller_manager': mapped,
            'trajectory_execution': deepcopy(original['trajectory_execution'])}


def load_ros2_controllers(directory):
    original = yaml.safe_load((Path(directory)/'ros2_controllers_rs.yaml').read_text())
    manager = deepcopy(original['controller_manager']['ros__parameters'])
    result = {'controller_manager': {'ros__parameters': manager}}
    for old in ('rebotarm_controller', 'gripper_controller'):
        kind = manager.pop(old)
        for side in ('left', 'right'):
            name = side+('_arm_controller' if old == 'rebotarm_controller' else '_gripper_controller')
            manager[name] = deepcopy(kind)
            entry = deepcopy(original[old])
            entry['ros__parameters']['joints'] = [side+'_'+j for j in entry['ros__parameters']['joints']]
            result[name] = entry
    return result
