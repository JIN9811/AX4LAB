"""Isolated virtual MoveIt planning graph: NO controllers, execution or cameras."""
import os
from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess, RegisterEventHandler, EmitEvent
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.planning_home import measured_home_planning

def generate_launch_description():
    if os.environ.get('ROS_DOMAIN_ID')!='175':raise RuntimeError('Virtual scan must use isolated domain 175')
    share=Path(get_package_share_directory('rebot_vr_mock'))
    urdf,srdf=build_model(share/'vendor', managed_grippers=True, standalone=True)
    srdf,planning=measured_home_planning(srdf,load_moveit_config(share/'config/seeed'))
    description={'robot_description':urdf,'robot_description_semantic':srdf}
    return LaunchDescription([
        Node(package='rebot_vr_mock',executable='utm_scene',output='screen'),
        Node(package='rebot_vr_mock',executable='gripper_assets',output='screen'),
        Node(package='robot_state_publisher',executable='robot_state_publisher',parameters=[description]),
        Node(package='moveit_ros_move_group',executable='move_group',parameters=[description|planning,{
            'allow_trajectory_execution':False,'publish_robot_description_semantic':True,
            'publish_planning_scene':True,'publish_geometry_updates':True,'publish_state_updates':True,
            'planning_pipelines':['ompl'],'default_planning_pipeline':'ompl'}]),
        ExecuteProcess(cmd=['python3','/workspace/tools/scale_scene.py','--ros-args','-p','virtual_status_file:=/workspace/.runtime/object-tasks/virtual-feedback.json'],output='screen')])
