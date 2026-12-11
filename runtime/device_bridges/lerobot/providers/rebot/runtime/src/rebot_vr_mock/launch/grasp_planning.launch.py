"""Isolated bilateral grasp planning; no controllers and no execute capability."""
from pathlib import Path
import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction, ExecuteProcess
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config

def nodes(context):
    if os.environ.get('ROS_DOMAIN_ID')!='74':
        raise RuntimeError('Grasp planning preview requires ROS_DOMAIN_ID=74, isolated from motors')
    share=Path(get_package_share_directory('rebot_vr_mock'))
    workspace=Path(LaunchConfiguration('workspace').perform(context))
    urdf,srdf=build_model(share/'vendor', managed_grippers=True)
    description={'robot_description':urdf,'robot_description_semantic':srdf}
    common=description|load_moveit_config(share/'config/seeed')
    # Upstream names RRTConnect but omits its definition in the pinned YAML.
    common['ompl']['planner_configs']={'RRTConnect':{'type':'geometric::RRTConnect','range':0.0}}
    return [
        Node(package='robot_state_publisher',executable='robot_state_publisher',parameters=[description]),
        Node(package='moveit_ros_move_group',executable='move_group',parameters=[common,{
            'allow_trajectory_execution':False,'publish_robot_description_semantic':True,
            'publish_planning_scene':True,'publish_geometry_updates':True,
            'publish_state_updates':True,'publish_transforms_updates':True,
            'planning_pipelines':['ompl'],'default_planning_pipeline':'ompl'}]),
        ExecuteProcess(cmd=['python3',str(workspace/'tools/grasp_planning_preview.py'),
                            '--snapshots',LaunchConfiguration('snapshots'),
                            '--status-file',LaunchConfiguration('status_file')],output='screen'),
        ExecuteProcess(cmd=['python3',str(workspace/'tools/scale_scene.py')],output='screen'),
        Node(package='rviz2',executable='rviz2',name='grasp_planning_rviz',
             arguments=['-d',str(share/'config/grasp_planning.rviz')],parameters=[common])]

def generate_launch_description():
    return LaunchDescription([
        Node(package='rebot_vr_mock',executable='utm_scene',output='screen'),
        Node(package='rebot_vr_mock',executable='gripper_assets',output='screen'),
        DeclareLaunchArgument('workspace',default_value='/workspace'),
        DeclareLaunchArgument('snapshots',default_value='/workspace/.runtime/graspnet/both'),
        DeclareLaunchArgument('status_file',default_value='/runtime-state/hardware-sink-status.json'),
        OpaqueFunction(function=nodes)])
