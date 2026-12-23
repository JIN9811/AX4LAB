"""Private snapshot planner. No execution controllers, CAN or physical topics."""
import json,os
from pathlib import Path
from launch import LaunchDescription
from launch_ros.actions import Node
from rebot_vr_mock.moveit_config import load_moveit_config

def generate_launch_description():
    if os.environ.get('ROS_DOMAIN_ID')!='177':raise RuntimeError('Held route planner domain must be 177')
    root=Path(__file__).resolve().parents[1]
    seed=json.loads(Path('/results/seed.json').read_text())
    cfg=load_moveit_config(root/'src/rebot_vr_mock/config/seeed')
    cfg['ompl']['planner_configs']={'RRTConnect':{'type':'geometric::RRTConnect','range':0.0}}
    cfg['ompl']['response_adapters'].insert(1,'rebot_pinocchio_kinematics/HomeContactValidation')
    recovery=seed.get('recovery',{})
    # launch_ros cannot infer an empty array type. With no recovery joints the
    # adapter declares its own typed empty defaults; populated bounds stay exact.
    if not any(recovery.values()):recovery={}
    return LaunchDescription([
        Node(package='robot_state_publisher',executable='robot_state_publisher',parameters=[seed['description']]),
        Node(package='moveit_ros_move_group',executable='move_group',parameters=[seed['description']|cfg|recovery,{
            'allow_trajectory_execution':False,'publish_robot_description_semantic':True,
            'publish_planning_scene':True,'publish_geometry_updates':True,'publish_state_updates':True,
            'planning_pipelines':['ompl'],'default_planning_pipeline':'ompl'}])])
