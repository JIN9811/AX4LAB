"""No hardware argument: this entry point can only load GenericSystem."""
from pathlib import Path
import os
import sys
import tempfile
import json
import time
import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, RegisterEventHandler, EmitEvent, OpaqueFunction, ExecuteProcess
from launch.conditions import IfCondition
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from rebot_vr_mock.model import build_model, SIDES, seed_mock_from_measured
from rebot_vr_mock.moveit_config import load_moveit_config, load_ros2_controllers
from rebot_vr_mock.side_identity import SIDE_SCHEMA


def build_nodes(context):
    share = Path(get_package_share_directory('rebot_vr_mock'))
    measured_display=LaunchConfiguration('measured_display').perform(context)=='true'
    state_file=LaunchConfiguration('measured_start_file').perform(context)
    standalone = not state_file and not measured_display
    urdf, srdf = build_model(share / 'vendor', managed_grippers=True, standalone=standalone,
                             initial_state=LaunchConfiguration('initial_state').perform(context))
    if state_file:
        state=json.loads(Path(state_file).read_text())
        if state.get('side_schema')!=SIDE_SCHEMA:
            raise RuntimeError('Measured startup side names do not match this model')
        if not 0<=time.time()-state['timestamp']<=2 or state['fault'] or state['enabled']:
            raise RuntimeError('Measured start requires fresh, fault-free, torque-OFF feedback')
        urdf,adjusted=seed_mock_from_measured(urdf,state['raw'])
        print('Virtual initial-state limit projections (rad); measured display unchanged:',adjusted)
    if measured_display and not state_file:
        raise RuntimeError('Measured display/output session requires measured_start_file')
    description = {'robot_description': urdf, 'robot_description_semantic': srdf}
    # One execution duration shared by IK step bounds and JTC/gripper commands.
    common = description | load_moveit_config(share / 'config/seeed') | {'command_duration_s': .02}
    controllers = load_ros2_controllers(share / 'config/seeed')
    names = [name for name, config in controllers['controller_manager']['ros__parameters'].items()
             if isinstance(config, dict) and 'type' in config]
    temporary = tempfile.NamedTemporaryFile(mode='w', prefix='rebot-mock-', suffix='.yaml', delete=False)
    yaml.safe_dump(controllers, temporary)
    temporary.close()
    control = Node(package='controller_manager', executable='ros2_control_node',
                   parameters=[{'robot_description': urdf}, temporary.name], output='log')
    supervisor = Node(package='rebot_vr_mock', executable='supervisor',
                      parameters=[common, {'standalone_mock': standalone}], output='screen')
    nodes = [DeclareLaunchArgument('rviz', default_value='false'),
             DeclareLaunchArgument('web', default_value='false'),
             control,
             Node(package='robot_state_publisher', executable='robot_state_publisher',
                  parameters=[description, {'publish_frequency': 100.0}], output='log'),
             Node(package='controller_manager', executable='spawner', arguments=names+['--controller-manager-timeout','60'], output='screen'),
             supervisor]
    move_group = Node(package='moveit_ros_move_group', executable='move_group', output='log',
        parameters=[common, {'allow_trajectory_execution': False,
          'publish_robot_description_semantic': True,
          'publish_planning_scene': True, 'publish_geometry_updates': True,
          'publish_state_updates': True, 'publish_transforms_updates': True,
          'planning_pipelines': ['ompl'], 'default_planning_pipeline': 'ompl'}])
    nodes.append(move_group)
    nodes.append(Node(package='rebot_vr_mock',executable='utm_scene',output='screen'))
    nodes.append(Node(package='rebot_vr_mock',executable='gripper_assets',output='screen'))
    if LaunchConfiguration('ik_backend').perform(context) == 'placo':
        python = Path(LaunchConfiguration('placo_python').perform(context))
        if not python.is_file():
            raise RuntimeError('Placo runtime missing: install requirements-placo.txt or rebuild Docker image')
        site = python.parent.parent / f'lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages'
        cmeel = site / 'cmeel.prefix'
        # Isolate Placo/Pinocchio's NumPy-2 ABI from the ROS system Pinocchio.
        env = {'PYTHONPATH': str(cmeel / f'lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages')
               + os.pathsep + os.environ.get('PYTHONPATH', ''),
               'LD_LIBRARY_PATH': str(cmeel / 'lib') + os.pathsep + os.environ.get('LD_LIBRARY_PATH', '')}
        ik_bridge = Node(package='rebot_vr_mock', executable='placo_pose_bridge',
                         prefix=str(python), additional_env=env, parameters=[common], output='log')
    else:
        ik_bridge = Node(package='rebot_pinocchio_kinematics', executable='pinocchio_pose_bridge',
                         parameters=[common], output='log')
    nodes.append(ik_bridge)
    if measured_display:
        # Use the same stationary scale visual/collision publisher as planning.
        nodes.append(ExecuteProcess(cmd=[sys.executable, '/workspace/tools/scale_scene.py'],
                                    output='log'))
        # Display actual encoder feedback without modifying the verified virtual
        # target/IK/JTC path. Separate TF topics prevent two transform writers.
        nodes.append(Node(package='robot_state_publisher',executable='robot_state_publisher',
            name='measured_robot_state_publisher',
            parameters=[description,{'publish_frequency':100.}],
            remappings=[('joint_states','/hardware/joint_states'),('tf','/measured/tf'),
                        ('tf_static','/measured/tf_static'),('robot_description','/measured/robot_description')],
            output='log'))
    nodes += [Node(package='rviz2', executable='rviz2',
                   arguments=['-d', str(share/'config'/('physical-output.rviz' if measured_display else 'mock.rviz'))],
                   remappings=[('/tf','/measured/tf'),('/tf_static','/measured/tf_static')] if measured_display else [],
                   parameters=[common], condition=IfCondition(LaunchConfiguration('rviz')), output='log')]
    nodes.append(Node(package='rebot_vr_mock',executable='webxr_bridge',
                      arguments=['--host','0.0.0.0','--cert','/tmp/rebot.crt','--key','/tmp/rebot.key'],
                      condition=IfCondition(LaunchConfiguration('web')),output='screen'))
    for critical in (control, supervisor, move_group, ik_bridge):
        nodes.append(RegisterEventHandler(OnProcessExit(target_action=critical,
                      on_exit=[EmitEvent(event=Shutdown(reason='Required mock component exited'))])))
    return nodes


def generate_launch_description():
    local_python = Path('/workspace/.runtime/placo/bin/python')
    return LaunchDescription([
        DeclareLaunchArgument('ik_backend', default_value='placo', choices=['placo', 'pinocchio']),
        DeclareLaunchArgument('measured_display',default_value='false',choices=['true','false']),
        DeclareLaunchArgument('measured_start_file',default_value=''),
        DeclareLaunchArgument('placo_python', default_value=str(local_python) if local_python.is_file() else '/opt/placo-venv/bin/python'),
        DeclareLaunchArgument('initial_state', default_value='home', choices=['home', 'seeed_demo'],
                              description='Official home by default; seeed_demo is an official Seeed draw-square start pose'),
        OpaqueFunction(function=build_nodes),
    ])
