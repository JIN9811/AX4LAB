"""Both model-specific MTC plans without live hardware, cameras or action clients."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from geometry_msgs.msg import Pose
from moveit_msgs.msg import AllowedCollisionEntry, AttachedCollisionObject, CollisionObject, PlanningScene, RobotTrajectory
from rclpy.serialization import deserialize_message, serialize_message
from shape_msgs.msg import SolidPrimitive
from grasp_planning_smoke import candidate, fixture_robot

def main(binary):
    assert os.environ['ROS_DOMAIN_ID'] == '179'
    description = subprocess.run([binary, '--describe-transfer'], capture_output=True, text=True, timeout=10,
                                 env=dict(os.environ, ROS_DOMAIN_ID='describe_requires_no_ros'))
    assert description.returncode == 0, description.stderr
    template = json.loads(description.stdout)
    assert template['schema'] == 'rebot.mtc.transfer-graph.v1'
    assert 'arm' not in template and 'candidate' not in template
    stages = template['stages']
    assert [(stage['type'], stage['parent']) for stage in stages[:4]] == [
        ('Task', None), ('FixedState', 'task'), ('Fallbacks', 'task'), ('SerialContainer', 'fallbacks')]
    assert [stage['type'] for stage in stages[4:]] == [
        'MoveTo', 'MoveTo', 'MoveTo', 'ModifyPlanningScene', 'MoveTo', 'ModifyPlanningScene',
        'MoveTo', 'MoveTo', 'MoveTo', 'ModifyPlanningScene', 'MoveTo']
    assert all(stage['parent'] == 'candidate' for stage in stages[4:])
    assert all('solved' not in stage and 'native_id' not in stage for stage in stages)
    assert template['editable']['strategy'] == 'fallbacks'
    branch, = template['editable']['branches']
    assert [(stage['id'], stage['name']) for stage in [branch, *branch['stages']]] == [
        (stage['id'], stage['name']) for stage in stages[3:]]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        urdf, srdf, names, extra = fixture_robot()
        for side in ['left', 'right']:
            finger_joints = []
            for i in [1, 2]:
                joint = f'{side}_gripper_joint{i}'
                link = f'{side}_finger{i}'
                direction = 1 if i == 1 else -1
                urdf = urdf.replace('</robot>', (
                    f'<link name="{link}"><collision><geometry><sphere radius="0.003"/>'
                    f'</geometry></collision></link><joint name="{joint}" type="prismatic">'
                    f'<parent link="{side}_tcp"/><child link="{link}"/>'
                    f'<origin xyz="0.015 {direction * 0.009} 0"/><axis xyz="0 {direction} 0"/>'
                    '<limit lower="0" upper="0.05" velocity="1" effort="10"/></joint></robot>'
                ))
                finger_joints.append(f'<joint name="{joint}"/>')
                names.append(joint)
            srdf = srdf.replace('</robot>', f'<group name="{side}_gripper">{"".join(finger_joints)}</group></robot>')
            home = ''.join(f'<joint name="{side}_joint{i}" value="0"/>' for i in range(1, 7))
            srdf = srdf.replace('</robot>', f'<group_state name="home" group="{side}_arm">{home}</group_state></robot>')
        params = dict(robot_description=urdf, robot_description_semantic=srdf, planning_pipelines=['ompl'])
        params['ompl.planning_plugins'] = ['ompl_interface/OMPLPlanner']
        for joint in names:
            prefix = 'robot_description_planning.joint_limits.' + joint
            params[prefix + '.has_acceleration_limits'] = True
            params[prefix + '.max_acceleration'] = 1.0
        params.update(extra)
        (root / 'params.yaml').write_text(yaml.safe_dump({'graspnet_pick_planner': {'ros__parameters': params}}))
        scene = PlanningScene(name='fixture', robot_model_name='bt_teaching_fixture')
        scene.robot_state.joint_state.name = names
        scene.robot_state.joint_state.position = [0.] * len(names)
        obj = CollisionObject(id='grasp_search_specimen')
        obj.header.frame_id = 'world'
        obj.pose.orientation.w = 1.
        pose = Pose()
        pose.orientation.w = 1.
        pose.position.x, pose.position.y = .08, -.3
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.01, .01, .01])]
        obj.primitive_poses = [pose]
        scene.world.collision_objects = [obj]
        scene.allowed_collision_matrix.entry_names = [obj.id, 'right_tcp']
        scene.allowed_collision_matrix.entry_values = [AllowedCollisionEntry(enabled=[False,True]),
                                                      AllowedCollisionEntry(enabled=[True,False])]
        def run(request, success=True):
            (root/'request.json').write_text(json.dumps(dict(side='right', **request)))
            (root/'scene.cdr').write_bytes(serialize_message(scene))
            p = subprocess.run([binary, directory, '--ros-args','--params-file',str(root/'params.yaml')],
                               capture_output=True, text=True, timeout=65)
            if (p.returncode == 0) != success:
                raise AssertionError(p.stdout + p.stderr)
            if success and not request['phase'].startswith('validate_'):
                result=json.loads((root/'result.json').read_text())
                return result, [deserialize_message((root/f'segment-{i}.cdr').read_bytes(), RobotTrajectory).joint_trajectory
                                for i in range(result['segments'])]
            return p.stdout + p.stderr
        choice = candidate(2, .04, .08, -.3)
        scene.world.collision_objects = []
        result, (view,) = run(dict(phase='observe', candidates=[dict(index=4, target=choice['pregrasp'])]))
        assert result['index'] == 4 and abs(view.points[-1].positions[view.joint_names.index('right_joint1')] - .04) < .001
        scene.world.collision_objects = [obj]
        result, (pre, approach) = run(dict(phase='approach', candidates=[choice]))
        assert result['index'] == 2
        def end(path, joint):
            return path.points[-1].positions[path.joint_names.index('right_joint' + str(joint))]
        assert abs(end(pre, 1)-.04) < .001 and abs(end(approach, 1)-.08) < .001
        _, (_, _, simulated_lift) = run(dict(phase='approach', preview=True, candidates=[choice]))
        assert abs(end(simulated_lift, 3) - .05) < .001

        # The specimen sits forward of the wrist. The blocker touches only the
        # carried specimen at the first option's destination.
        def box(name, x, z, dims):
            collision = CollisionObject(id=name)
            collision.header.frame_id = 'world'
            collision.pose.orientation.w = 1.
            location = Pose()
            location.orientation.w = 1.
            location.position.x, location.position.y, location.position.z = x, -.3, z
            collision.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=dims)]
            collision.primitive_poses = [location]
            return collision

        def transfer_choice(index, x):
            def pose_at(x, z):
                return dict(position=[x, -.3, z], orientation=[0., 0., 0., 1.])
            return dict(choice, index=index, closed_finger=.018, carry=pose_at(x, .06),
                        place=pose_at(x, .0005), retreat=pose_at(x - .025, .05))

        for joint in ('right_gripper_joint1', 'right_gripper_joint2'):
            scene.robot_state.joint_state.position[names.index(joint)] = .039
        transfer_specimen = box(obj.id, .102, 0., [.01, .01, .01])
        source = box('cas_scale_pan', .102, -.010, [.016, .04, .01])
        destination = box('qm100t_fixed', .322, -.010, [.016, .04, .01])
        blocker = box('destination-blocker', .222, .002, [.01, .01, .012])
        scene.world.collision_objects = [transfer_specimen, source, destination, blocker]
        transfer = dict(phase='transfer', preview=True,
                        source_support=dict(id=source.id, z=-.005),
                        destination_support=dict(id=destination.id, z=-.005),
                        candidates=[transfer_choice(4, .20), transfer_choice(5, .30)])
        result, arm_paths = run(transfer)
        assert result['index'] == 5 and result['segments'] == 6
        assert result['arm_stages'] == ['pregrasp', 'grasp', 'lift', 'carry', 'place', 'retreat']
        graph = result['mtc_graph']
        assert graph['schema'] == template['schema'] and graph['arm'] == 'right' and graph['candidate'] == 5
        solved = graph['stages']
        assert [(stage['id'], stage['type'], stage['parent']) for stage in solved] == [
            (stage['id'], stage['type'], stage['parent']) for stage in stages]
        assert solved[3]['name'] == 'Candidate 5'
        assert all(stage['solved'] is True and stage['native_id'] > 0 for stage in solved), solved
        assert len({stage['native_id'] for stage in solved}) == len(solved)
        assert all(stage['waypoints'] >= 2 and stage['duration_s'] > 0
                   for stage in solved if stage['type'] == 'MoveTo')
        arm_stages = [stage for stage in solved if stage.get('phase') in
                      {'PREGRASP', 'APPROACH', 'LIFT', 'CARRY', 'DESCEND', 'RETREAT'}]
        assert [stage['waypoints'] for stage in arm_stages] == [len(path.points) for path in arm_paths]
        assert not (root / 'segment-6.cdr').exists()
        assert all(set(path.joint_names) == set(names[6:12]) for path in arm_paths)
        for path, (x, z) in zip(arm_paths, [(.04, 0.), (.08, 0.), (.08, .05),
                                           (.3, .06), (.3, .0005), (.275, .05)], strict=True):
            assert abs(end(path, 1) - x) < .001 and abs(end(path, 3) - z) < .001
        assert 'private preview scene' in run(dict(transfer, preview=False), False)
        finger_blocker = box('finger-close-blocker', .095, 0., [.006, .006, .006])
        finger_blocker.primitive_poses[0].position.y = -.262
        scene.world.collision_objects = [transfer_specimen, source, destination, finger_blocker]
        assert 'Close fingers on specimen' in run(dict(transfer, candidates=[transfer_choice(5, .30)]), False)

        def start_from(path, finger):
            for name, position in zip(path.joint_names, path.points[0].positions, strict=True):
                scene.robot_state.joint_state.position[names.index(name)] = position
            for joint in ('right_gripper_joint1', 'right_gripper_joint2'):
                scene.robot_state.joint_state.position[names.index(joint)] = finger

        start_from(arm_paths[2], .018)
        attached = box(obj.id, .022, 0., [.01, .01, .01])
        attached.header.frame_id = 'right_tcp'
        attached.primitive_poses[0].position.y = 0.
        scene.robot_state.attached_collision_objects = [
            AttachedCollisionObject(link_name='right_tcp', object=attached, touch_links=['right_tcp'])]
        scene.world.collision_objects = [source, destination, blocker]
        check_held = dict(phase='validate_transfer', source_support=transfer['source_support'])
        run(check_held)
        loaded_obstacle = box('loaded-only-obstacle', .322, .03, [.008, .008, .008])
        scene.world.collision_objects = [source, destination, blocker, loaded_obstacle]
        rejected = run(check_held, False)
        assert 'Collision on final right_arm trajectory' in rejected and 'loaded-only-obstacle' in rejected
        scene.world.collision_objects = [source, destination, blocker]
        carry = root / 'segment-3.cdr'
        original = carry.read_bytes()
        discontinuous = deserialize_message(original, RobotTrajectory)
        discontinuous.joint_trajectory.points[0].positions[0] += .01
        carry.write_bytes(serialize_message(discontinuous))
        assert 'Arm differs from preplanned segment start' in run(check_held, False)
        carry.write_bytes(original)

        # The arm is still at the camera pose in the live scene. Loaded HOME
        # must instead start from the hypothetical end of the held carry.
        for name, value in zip(arm_paths[3].joint_names, arm_paths[3].points[-1].positions, strict=True):
            scene.robot_state.joint_state.position[names.index(name)] = value
        result, (loaded_home,) = run(dict(phase='held_home'))
        for name, value in zip(loaded_home.joint_names, loaded_home.points[0].positions, strict=True):
            assert abs(value - scene.robot_state.joint_state.position[names.index(name)]) < 1e-5
        assert max(map(abs, loaded_home.points[-1].positions)) <= .0001
        assert 'empty gripper' in run(dict(phase='home'), False)

        start_from(arm_paths[5], .039)
        scene.robot_state.attached_collision_objects = []
        assert 'Missing specimen' in run(dict(phase='held_home'), False)
        placed = box(obj.id, .322, .0005, [.01, .01, .01])
        scene.world.collision_objects = [source, destination, blocker, placed]
        (root / 'lift.cdr').write_bytes((root / 'segment-5.cdr').read_bytes())
        run(dict(phase='validate_retreat'))
        placed.primitive_poses[0].position.x, placed.primitive_poses[0].position.z = .287, .024
        assert 'Collision on final right_arm trajectory' in run(dict(phase='validate_retreat'), False)

        for joint in names[6:12]:
            scene.robot_state.joint_state.position[names.index(joint)] = 0.
        scene.world.collision_objects = [transfer_specimen, source, destination, blocker]

        def move(identifier, name, target, solver='cartesian'):
            return dict(id=identifier, name=name, target=target, solver=solver)

        def action(name):
            return dict(id=name, name=name.replace('_', ' '), action=name)

        loaded_route = dict(id='loaded', name='시편 운반', stages=[
            move('edited-start', 'Start with Cartesian', 'pregrasp'),
            move('edited-grasp', 'Approach in joint space', 'grasp', 'ompl'),
            move('edited-close', 'Grip', 'close', 'joint'), action('attach'),
            move('edited-lift', 'Lift', 'lift'), action('restore_source_collision'),
            move('edited-carry', 'Travel', 'carry', 'ompl'),
            move('edited-place', 'Descend', 'place'),
        ])
        short_route = dict(id='short', name='Alternate route', stages=[
            move('short-start', 'Only a pregrasp', 'pregrasp'),
        ])
        edited = dict(strategy='fallbacks', branches=[loaded_route, short_route])
        result, paths = run(dict(transfer, mtc=edited))
        assert result['index'] == 5 and result['segments'] == 5
        assert result['arm_stages'] == ['pregrasp', 'grasp', 'lift', 'carry', 'place']
        solved = result['mtc_graph']['stages']
        assert [(stage['id'], stage['name']) for stage in solved[3:]] == [
            (stage['id'], stage['name']) for stage in [loaded_route, *loaded_route['stages']]]
        assert all(stage['solved'] and stage['native_id'] > 0 for stage in solved)
        assert solved[4]['solver'] == 'CartesianPath' and solved[5]['solver'] == 'PipelinePlanner (ompl/RRTConnect)'
        for path, (x, z) in zip(paths, [(.04, 0.), (.08, 0.), (.08, .05), (.3, .06), (.3, .0005)], strict=True):
            assert abs(end(path, 1) - x) < .001 and abs(end(path, 3) - z) < .001

        unreachable_route = dict(id='unreachable', name='Out of bounds', stages=[
            move('too-far', 'Unreachable TCP', 'retreat'),
        ])
        distant_choice = transfer_choice(12, .30)
        distant_choice['retreat']['position'][0] = 5.
        alternative = dict(strategy='alternatives', branches=[unreachable_route, short_route])
        result, (path,) = run(dict(transfer, mtc=alternative, candidates=[distant_choice]))
        assert (result['index'], result['segments'], result['arm_stages']) == (12, 1, ['pregrasp'])
        assert abs(end(path, 1) - .04) < .001
        solved = result['mtc_graph']['stages']
        assert [(stage['id'], stage['type']) for stage in solved] == [
            ('task', 'Task'), ('scene', 'FixedState'), ('fallbacks', 'Alternatives'),
            ('short', 'SerialContainer'), ('short-start', 'MoveTo')]
        assert all(stage['solved'] and stage['native_id'] > 0 for stage in solved)

        reordered = dict(id='reordered', name='Lift pose first', stages=[
            move('lift-first', 'Lift pose', 'lift'), move('pregrasp-last', 'Pregrasp pose', 'pregrasp'),
        ])
        result, (first, second) = run(dict(transfer, mtc=dict(edited, branches=[reordered])))
        assert result['arm_stages'] == ['lift', 'pregrasp']
        assert abs(end(first, 3) - .05) < .001 and abs(end(second, 1) - .04) < .001

        scene_only = dict(id='scene-only', name='Attach in place', stages=[action('attach')])
        result, paths = run(dict(transfer, mtc=dict(edited, branches=[scene_only])))
        assert (result['index'], result['segments'], result['arm_stages'], paths) == (4, 0, [], [])

        for invalid in [None, dict(edited, strategy='sequence'), dict(edited, branches=[]),
                        dict(edited, branches=[dict(short_route, id='task')]),
                        dict(edited, branches=[dict(short_route, name='Invalid\u0085line')]),
                        dict(edited, branches=[dict(short_route, name='\u3000')]),
                        dict(edited, branches=[dict(short_route, stages=[move('short', 'Duplicate', 'grasp')])]),
                        dict(edited, branches=[dict(short_route, stages=[move('x', 'Wrong', 'close', 'ompl')])]),
                        dict(edited, branches=[dict(short_route, stages=[move('x', 'Wrong', 'grasp', 'joint')])]),
                        dict(edited, branches=[dict(short_route, stages=[dict(action('attach'), target='grasp')])])]:
            assert 'Invalid MTC transfer' in run(dict(transfer, mtc=invalid), False)

        repeat = dict(strategy='fallbacks', grasp_profile='specimen_faces', branches=[dict(
            id='utm-repeat', name='Specimen on UTM', stages=[
                move('seeded-start', 'Seeded pregrasp', 'pregrasp', 'seeded_ompl'),
                move('straight', 'Insert', 'grasp'), move('grip', 'Grip', 'close', 'joint'), action('attach'),
                move('rise', 'Lift', 'lift'), action('restore_source_collision'),
                move('seeded-carry', 'Seeded carry', 'carry', 'seeded_ompl'),
                move('hover', 'Descend to hover', 'hover'), move('touchdown', 'Touchdown', 'place'),
                move('release', 'Open', 'open', 'joint'), action('detach'),
                move('leave', 'Retreat', 'retreat'), move('home', 'Home', 'home', 'ompl'),
            ])])
        repeat_choice = dict(transfer_choice(20, .30), pregrasp_seed=[2., 0., 0., 0., 0., 0.],
                             carry_seed=[.3, 0., .06, 0., 0., 0.],
                             lift=dict(position=[.08, -.3, .052], orientation=[0., 0., 0., 1.]),
                             hover=dict(position=[.3, -.3, .0065], orientation=[0., 0., 0., 1.]))
        request = dict(transfer, mtc=repeat, candidates=[repeat_choice])
        assert 'Invalid MTC transfer motion solver' in run(dict(request, mtc=dict(
            strategy='fallbacks', branches=repeat['branches'])), False)
        result, paths = run(request)
        assert result['arm_stages'] == ['pregrasp', 'grasp', 'lift', 'carry', 'hover', 'place', 'retreat', 'home']
        assert result['mtc_graph']['candidate'] == 20
        graph_stages = {stage['id']: stage for stage in result['mtc_graph']['stages']}
        assert graph_stages['seeded-start']['type'] == graph_stages['seeded-carry']['type'] == 'MoveTo'
        assert [graph_stages[id]['phase'] for id in ('hover', 'touchdown', 'home')] == ['DESCEND', 'TOUCHDOWN', 'HOME']
        for path, (x, z) in zip(paths, [(.04, 0.), (.08, 0.), (.08, .052), (.3, .06),
                                       (.3, .0065), (.3, .0005), (.275, .05), (0., 0.)], strict=True):
            assert abs(end(path, 1) - x) < .001 and abs(end(path, 3) - z) < .001
        assert 'Invalid carry_seed' in run(dict(request, candidates=[dict(repeat_choice, carry_seed=[0.])]), False)
        # A stale recorded seed now falls back to the incoming arm state.
        run(dict(request, candidates=[dict(repeat_choice, carry_seed=[2.] * 6)]))

        start_from(paths[2], .018)
        scene.robot_state.attached_collision_objects = [
            AttachedCollisionObject(link_name='right_tcp', object=attached, touch_links=['right_tcp'])]
        scene.world.collision_objects = [source, destination, blocker]
        run(dict(check_held, held_segment_count=2))
        run(dict(check_held, held_segment_count=4))
        touchdown = root / 'segment-5.cdr'
        original = touchdown.read_bytes()
        discontinuous = deserialize_message(original, RobotTrajectory)
        discontinuous.joint_trajectory.points[0].positions[0] += .01
        touchdown.write_bytes(serialize_message(discontinuous))
        run(check_held)
        assert 'Arm differs from preplanned segment start' in run(dict(check_held, held_segment_count=4), False)
        touchdown.write_bytes(original)

        start_from(paths[6], .039)
        scene.robot_state.attached_collision_objects = []
        placed.primitive_poses[0].position.x, placed.primitive_poses[0].position.z = .322, .0005
        scene.world.collision_objects = [source, destination, blocker, placed]
        (root / 'lift.cdr').write_bytes((root / 'segment-6.cdr').read_bytes())
        home = root / 'home.cdr'
        home.write_bytes((root / 'segment-7.cdr').read_bytes())
        run(dict(phase='validate_retreat', include_home=True))
        discontinuous = deserialize_message(home.read_bytes(), RobotTrajectory)
        discontinuous.joint_trajectory.points[0].positions[0] += .01
        home.write_bytes(serialize_message(discontinuous))
        assert 'Arm differs from preplanned segment start' in run(dict(phase='validate_retreat', include_home=True), False)

        xyz = dict(position=[.08,-.3,.05], orientation=[0.,0.,0.,1.])
        assert 'Missing specimen on selected TCP' in run(dict(phase='lift',target=xyz),False)
        scene.world.collision_objects = []
        scene.robot_state.joint_state.position = [0.] * len(names)
        scene.robot_state.joint_state.position[names.index('right_joint1')] = .08
        obj.header.frame_id = 'right_tcp'
        pose.position.x, pose.position.y = 0., 0.
        obj.primitive_poses = [pose]
        scene.robot_state.attached_collision_objects = [AttachedCollisionObject(link_name='right_tcp',object=obj,touch_links=['right_tcp'])]
        _, (lift,) = run(dict(phase='lift',target=xyz))
        assert abs(end(lift, 3)-.05)<.001
        print('MTC verified generic and seeded UTM transfers, including touchdown and return-home revalidation.')

if __name__ == '__main__':
    main(sys.argv[1])
