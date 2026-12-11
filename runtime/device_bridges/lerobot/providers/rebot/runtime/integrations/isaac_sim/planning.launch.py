"""MoveIt against Isaac domain 75 only. No motor owner or real sensor nodes."""
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess
from launch_ros.actions import Node
from rebot_vr_mock.moveit_config import load_moveit_config


def generate_launch_description():
    if os.environ.get('ROS_DOMAIN_ID') != '75':
        raise RuntimeError('Isaac planning requires ROS domain 75')
    root = Path('/workspace'); state = Path('/sim')
    snapshot = json.loads((state/'scene-snapshot.json').read_text())
    lab = Path(os.environ['AX4LAB_SCENE_ASSETS'])
    model=ET.parse(lab/'exports/isaac/robot.urdf').getroot()
    for mesh in model.findall('.//mesh'):
        filename=mesh.get('filename','')
        if filename.startswith('/'):
            path=Path(filename)
            if not path.is_file():raise RuntimeError('Missing robot mesh: '+filename)
            mesh.set('filename',path.as_uri())
    description = {'robot_description':ET.tostring(model,encoding='unicode'),
                   'robot_description_semantic':(lab/'exports/workcell.srdf').read_text()}
    cfg = load_moveit_config(root/'src/rebot_vr_mock/config/seeed')
    cfg['ompl']['planner_configs'] = {'RRTConnect':{'type':'geometric::RRTConnect','range':0.}}
    for side in ('left','right'):
        cfg['ompl'][side+'_arm']['planner_configs'] = ['RRTConnect']
    # Keep measured-start checking; the physical MIT override is not appropriate here.
    cfg['trajectory_execution'].update(allowed_start_tolerance=.04,allowed_goal_duration_margin=5.)
    cfg.update(use_sim_time=True,planning_physical_execution=False)
    common = description | cfg
    (state/'planner-model.json').write_text(json.dumps({'revision':snapshot['revision'], 'bed_revision':snapshot.get('bed_revision')}))
    nodes = [Node(package='robot_state_publisher',executable='robot_state_publisher',parameters=[common]),
             Node(package='moveit_ros_move_group',executable='move_group',parameters=[common,{
                 'capabilities':'move_group/ExecuteTaskSolutionCapability','allow_trajectory_execution':True,
                 'publish_robot_description_semantic':True,'publish_planning_scene':True,
                 'publish_geometry_updates':True,'publish_state_updates':True,'publish_transforms_updates':True,
                 'planning_pipelines':['ompl'],'default_planning_pipeline':'ompl'}],
                 remappings=[('execute_task_solution','/mtc_native/execute_task_solution')],output='screen'),
             ExecuteProcess(cmd=['python3',str(root/'integrations/isaac_sim/planning_scene.py')],output='screen')]
    if os.environ.get('AX4LAB_ISAAC_RVIZ') == '1':
        nodes.append(Node(package='rviz2',executable='rviz2',name='ax4lab_isaac_rviz',
                          arguments=['-d',str(root/'.runtime/workcell-scene/preview/scene.rviz')],parameters=[common]))
    return LaunchDescription(nodes)
