"""Standalone virtual planning graph. No execution controllers or physical IO."""
import os
from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess
from launch_ros.actions import Node
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.bimanual_reorient import virtual_domain

def generate_launch_description():
    virtual_domain(os.environ.get('ROS_DOMAIN_ID'))
    root=Path(__file__).resolve().parents[1]
    model_root=Path(os.environ.get('REBOT_MODEL_ROOT',str(root)))
    urdf,srdf=build_model(model_root/'src/rebot_vr_mock/vendor', managed_grippers=True, standalone=True)
    cfg=load_moveit_config(root/'src/rebot_vr_mock/config/seeed')
    cfg['ompl']['planner_configs']={'RRTConnect':{'type':'geometric::RRTConnect','range':0.0}}
    # Unlike physical planning, do not install MeasuredStartBounds: all
    # speculative starts belong to the explicitly simulated joint state.
    description={'robot_description':urdf,'robot_description_semantic':srdf}
    nodes=[
      Node(package='rebot_vr_mock',executable='utm_scene',output='screen'),
      Node(package='rebot_vr_mock',executable='gripper_assets',output='screen'),
        Node(package='robot_state_publisher',executable='robot_state_publisher',parameters=[description]),
      Node(package='moveit_ros_move_group',executable='move_group',parameters=[description|cfg,{
        'allow_trajectory_execution':False,'publish_robot_description_semantic':True,
        'publish_planning_scene':True,'publish_geometry_updates':True,'publish_state_updates':True,
        'planning_pipelines':['ompl'],'default_planning_pipeline':'ompl'}])]
    if os.environ.get('REORIENT_SESSION')=='1':
        nodes.append(ExecuteProcess(cmd=['python3',str(root/'tools/reorient_virtual.py'),'--output','/results','--speed',os.environ.get('REORIENT_SPEED','3')],output='screen'))
    if os.environ.get('REORIENT_GUI')=='1':
        nodes.append(Node(package='rviz2',executable='rviz2',name='spinodoid_virtual_rviz',arguments=['-d',str(root/'config/reorient-virtual.rviz')],parameters=[description]))
    return LaunchDescription(nodes)
