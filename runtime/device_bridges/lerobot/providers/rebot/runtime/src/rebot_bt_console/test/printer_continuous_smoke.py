"""Both-arm printer withdrawal timing; isolated model, no hardware/action clients."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml
from geometry_msgs.msg import Pose
from moveit_msgs.msg import AllowedCollisionEntry, CollisionObject, PlanningScene, RobotTrajectory
from rclpy.serialization import deserialize_message, serialize_message
from shape_msgs.msg import SolidPrimitive
from grasp_planning_smoke import fixture_robot, candidate


def main(binary):
    assert os.environ['ROS_DOMAIN_ID'] == '179'
    urdf, srdf, names, extra = fixture_robot()
    for side in ('left', 'right'):
        fingers = []
        for i in (1, 2):
            joint = f'{side}_gripper_joint{i}'
            urdf = urdf.replace('</robot>', f'<link name="{side}_finger{i}"/><joint name="{joint}" type="prismatic">'
                f'<parent link="{side}_tcp"/><child link="{side}_finger{i}"/><axis xyz="0 1 0"/>'
                '<limit lower="0" upper="0.05" velocity="1" effort="10"/></joint></robot>')
            names.append(joint)
            fingers.append(f'<joint name="{joint}"/>')
        home = ''.join(f'<joint name="{side}_joint{i}" value="0"/>' for i in range(1, 7))
        srdf = srdf.replace('</robot>', f'<group name="{side}_gripper">{"".join(fingers)}</group>'
            f'<group_state name="home" group="{side}_arm">{home}</group_state></robot>')
    params = dict(robot_description=urdf, robot_description_semantic=srdf, planning_pipelines=['ompl'], **extra)
    params['ompl.planning_plugins'] = ['ompl_interface/OMPLPlanner']
    for joint in names:
        params[f'robot_description_planning.joint_limits.{joint}.has_acceleration_limits'] = True
        params[f'robot_description_planning.joint_limits.{joint}.max_acceleration'] = 1.

    def box(name, x, y, z, size):
        obj = CollisionObject(id=name)
        obj.header.frame_id = 'world'
        obj.pose.position.x, obj.pose.position.y, obj.pose.position.z = x, y, z
        obj.pose.orientation.w = 1.
        local = Pose(); local.orientation.w = 1.
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=size)]
        obj.primitive_poses = [local]
        return obj

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/'params.yaml').write_text(yaml.safe_dump({'graspnet_pick_planner': {'ros__parameters': params}}))
        for side in ('right', 'left'):
            y = -.3 if side == 'right' else .3
            scene = PlanningScene(name='printer-fixture', robot_model_name='bt_teaching_fixture')
            scene.robot_state.joint_state.name = names
            scene.robot_state.joint_state.position = [.039 if '_gripper_' in name else 0. for name in names]
            support = 'ax4lab_printer_'+side+'_bed_z'
            scene.world.collision_objects = [box('grasp_search_specimen', .08, y, 0., [.01]*3),
                                              box(support, .1, y, -.04, [.2, .2, .02])]
            scene.allowed_collision_matrix.entry_names = ['grasp_search_specimen', side+'_tcp']
            scene.allowed_collision_matrix.entry_values = [AllowedCollisionEntry(enabled=[False, True]),
                                                           AllowedCollisionEntry(enabled=[True, False])]
            (root/'scene.cdr').write_bytes(serialize_message(scene))
            for endpoint in ('observation', 'home'):
                steps = [('pregrasp', 'ompl'), ('grasp', 'cartesian'), ('close', 'joint'), ('attach',),
                         ('lift', 'cartesian'), ('restore_source_collision',), ('exit', 'cartesian'), (endpoint, 'ompl')]
                spec = dict(grasp_profile='held_home', strategy='fallbacks', branches=[dict(id='route', name='Printer pickup',
                    stages=[dict(id=step[0], name=step[0], **(dict(action=step[0]) if len(step)==1 else
                        dict(target=step[0], solver=step[1]))) for step in steps])])
                request = dict(side=side, phase='printer_pick_home', preview=True, mtc=spec,
                    candidates=[dict(candidate(0, .04, .08, y), closed_finger=.018)],
                    source_support=dict(id=support, z=-.03), printer_exit_direction=[-1., 0., 0.],
                    printer_exit_plane_m=.04, observation_joints={f'{side}_joint{i}':0. for i in range(1, 7)},
                    joint_velocity_scale=.2, joint_acceleration_scale=.2,
                    cartesian_velocity_scale=.2, cartesian_acceleration_scale=.2)
                (root/'request.json').write_text(json.dumps(request))
                result = subprocess.run([binary, str(root), '--ros-args', '--params-file', str(root/'params.yaml')],
                                        capture_output=True, text=True, timeout=45)
                assert result.returncode == 0, result.stdout + result.stderr
                report = json.loads((root/'result.json').read_text())
                merged, = report['continuous_segments']
                assert merged['targets'] == ['lift', 'exit', endpoint]
                assert merged['validation_segments'] == 2
                load = lambda name: deserialize_message((root/name).read_bytes(), RobotTrajectory).joint_trajectory
                path = load('continuous-0.cdr')
                first, tail = (load(f'continuous-0-validation-{i}.cdr') for i in (0, 1))
                assert first.points[0].positions == path.points[0].positions
                assert tail.points[-1].positions == path.points[-1].positions
                assert first.points[-1].positions == tail.points[0].positions
                assert [p.positions for p in first.points[:-1]+tail.points] == [p.positions for p in path.points]
                assert abs(first.points[-1].positions[path.joint_names.index(side+'_joint3')]-.05) < .003
                assert any(abs(v) > 1e-5 for v in first.points[-1].velocities), 'Lift boundary must not stop'
                exit_end = load('segment-3.cdr').points[-1].positions
                closest = min(path.points[1:-1], key=lambda p: sum((a-b)**2 for a,b in zip(p.positions, exit_end)))
                assert any(abs(v) > 1e-5 for v in closest.velocities), 'Exit boundary must not stop'
                times = [p.time_from_start.sec+p.time_from_start.nanosec/1e9 for p in path.points]
                assert all(a < b for a,b in zip(times, times[1:]))
    print('Both-arm printer withdrawal remains continuous across lift/exit and retains source-contact validation boundary.')


if __name__ == '__main__':
    main(sys.argv[1])
