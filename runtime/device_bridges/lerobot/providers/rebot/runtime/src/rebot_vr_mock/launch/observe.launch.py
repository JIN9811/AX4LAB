"""Observe physical joint feedback without controllers or command bridges."""
from pathlib import Path
import xml.etree.ElementTree as E
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config


def generate_launch_description():
    share = Path(get_package_share_directory('rebot_vr_mock'))
    urdf, srdf = build_model(share / 'vendor', managed_grippers=True)
    root = E.fromstring(urdf)
    for control in root.findall('ros2_control'):
        root.remove(control)
    description = {'robot_description': E.tostring(root, encoding='unicode'),
                   'robot_description_semantic': srdf}
    common = description | load_moveit_config(share / 'config/seeed')
    return LaunchDescription([
        Node(package='rebot_vr_mock',executable='utm_scene',output='screen'),
        Node(package='rebot_vr_mock',executable='gripper_assets',output='screen', parameters=[{'require_planning_scene': False}]),
        Node(package='robot_state_publisher', executable='robot_state_publisher',
             parameters=[description, {'publish_frequency': 100.}], output='log'),
        Node(package='moveit_ros_move_group', executable='move_group',
             parameters=[common, {'allow_trajectory_execution': False,
                 'publish_robot_description_semantic': True,
                 'publish_planning_scene': True, 'publish_geometry_updates': True,
                 'publish_state_updates': True, 'publish_transforms_updates': True,
                 'planning_pipelines': ['ompl'], 'default_planning_pipeline': 'ompl'}], output='log'),
        Node(package='rviz2', executable='rviz2', arguments=['-d', str(share / 'config/observe.rviz')],
             parameters=[common], output='log'),
    ])
