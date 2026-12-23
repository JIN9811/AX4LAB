"""Held-object scale/UTM planning in an isolated fixture, without hardware IO."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml
from geometry_msgs.msg import Pose
from moveit_msgs.msg import AttachedCollisionObject, CollisionObject, PlanningScene, RobotTrajectory
from rclpy.serialization import deserialize_message, serialize_message
from shape_msgs.msg import SolidPrimitive
from grasp_planning_smoke import fixture_robot


def main(binary):
    assert os.environ['ROS_DOMAIN_ID'] == '179'
    urdf, srdf, names, extra = fixture_robot()
    for side in ('left', 'right'):
        joints = []
        for i in (1, 2):
            joint = f'{side}_gripper_joint{i}'
            urdf = urdf.replace('</robot>', f'<link name="{side}_finger{i}"/><joint name="{joint}" type="prismatic">'
                f'<parent link="{side}_tcp"/><child link="{side}_finger{i}"/><axis xyz="0 1 0"/>'
                '<limit lower="0" upper="0.05" velocity="1" effort="10"/></joint></robot>')
            names.append(joint)
            joints.append(f'<joint name="{joint}"/>')
        home = ''.join(f'<joint name="{side}_joint{i}" value="0"/>' for i in range(1, 7))
        srdf = srdf.replace('</robot>', f'<group name="{side}_gripper">{"".join(joints)}</group>'
            f'<group_state name="home" group="{side}_arm">{home}</group_state></robot>')
    params = dict(robot_description=urdf, robot_description_semantic=srdf, planning_pipelines=['ompl'], **extra)
    params['ompl.planning_plugins'] = ['ompl_interface/OMPLPlanner']
    for joint in names:
        params[f'robot_description_planning.joint_limits.{joint}.has_acceleration_limits'] = True
        params[f'robot_description_planning.joint_limits.{joint}.max_acceleration'] = 1.

    def box(name, x, y, z, size, frame='world'):
        result = CollisionObject(id=name)
        result.header.frame_id = frame
        result.pose.position.x, result.pose.position.y, result.pose.position.z = x, y, z
        result.pose.orientation.w = 1.
        local = Pose(); local.orientation.w = 1.
        result.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=size)]
        result.primitive_poses = [local]
        return result

    steps = [('scale_carry','seeded_ompl'),('scale_hover','cartesian'),('scale_place','cartesian'),
             ('scale_open','joint'),('scale_detach',),('scale_retreat','cartesian'),
             ('read_weight','external'),('scale_allow_contact',),('scale_regrasp','cartesian'),
             ('scale_close','joint'),('scale_attach',),('scale_lift','cartesian'),
             ('restore_scale_collision',),('carry','seeded_ompl'),('hover','cartesian'),('place','cartesian'),
             ('open','joint'),('detach',),('retreat','cartesian'),('home','ompl')]
    stages = [dict(id=f's{i}',name=step[0],**(
        dict(operation='read_weight',timeout_s=12) if step[0]=='read_weight' else
        dict(action=step[0]) if len(step)==1 else dict(target=step[0],solver=step[1])))
        for i,step in enumerate(steps)]
    stages.insert(13,dict(id='home-transit',name='HOME transit',target='home_transit',solver='ompl'))
    stages.insert(13,dict(id='base-transit',name='Straight scale withdrawal',target='base_transit',
                          solver='cartesian',offset_m=[-.05,0.,0.]))
    next(stage for stage in stages if stage.get('target')=='retreat')['offset_m']=[.02,0.,0.]
    spec = dict(grasp_profile='weigh_transfer',strategy='fallbacks',branches=[dict(id='route',name='Weigh transfer',stages=stages)])
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/'params.yaml').write_text(yaml.safe_dump({'graspnet_pick_planner':{'ros__parameters':params}}))
        for side in ('right','left'):
            y = -.3 if side=='right' else .3
            pose = lambda x,z: dict(position=[x,y,z],orientation=[0.,0.,0.,1.])
            scene = PlanningScene(name='weigh-fixture',robot_model_name='bt_teaching_fixture')
            scene.robot_state.joint_state.name = names
            scene.robot_state.joint_state.position = [.018 if '_gripper_' in joint else 0. for joint in names]
            # Native planning must start with this attachment, not a fabricated world specimen.
            attached = box('grasp_search_specimen',0.,0.,0.,[.01,.01,.01],side+'_tcp')
            # Real pickup attachments retain geometry in primitive_poses relative
            # to the TCP. This catches applying that offset twice on release.
            attached.primitive_poses[0].position.x = .022
            second=Pose();second.orientation.w=1.;second.position.x=.022;second.position.y=.002;second.position.z=.001
            attached.primitives.append(SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.006,.006,.006]))
            attached.primitive_poses.append(second)
            scene.robot_state.attached_collision_objects = [AttachedCollisionObject(
                link_name=side+'_tcp',object=attached,touch_links=[side+'_tcp'])]
            scene.world.collision_objects = [box('cas_scale_pan',.122,y,-.010,[.016,.04,.01]),
                                             box('qm100t_fixed',.322,y,-.010,[.016,.04,.01])]
            choice = dict(index=0,closed_finger=.018,scale_carry=pose(.05,.06),scale_hover=pose(.1,.05),
                scale_place=pose(.1,.0005),scale_retreat=pose(.04,.0005),scale_regrasp=pose(.1,.0005),
                scale_lift=pose(.1,.05),base_transit=pose(.1,.05),carry=pose(.2,.06),hover=pose(.3,.05),place=pose(.3,.0005),
                retreat=pose(.275,.05),scale_settled_pose=pose(.122,0.),
                scale_regrasp_pose=pose(.122,.0005),object_settled_pose=pose(.322,0.))
            if side=='right':
                # An old recorded seed can lie outside the current IK basin
                # (or bounds). The incoming scale-lift state must still solve.
                choice['carry_seed']=[1000.]*6
            request = dict(side=side,phase='weigh_transfer',open_finger=.039,mtc=spec,candidates=[dict(choice,index=1,carry=pose(5.,.06)),choice],
                source_support=dict(id='cas_scale_pan',z=-.005),destination_support=dict(id='qm100t_fixed',z=-.005))
            def run():
                (root/'request.json').write_text(json.dumps(request))
                (root/'scene.cdr').write_bytes(serialize_message(scene))
                return subprocess.run([binary,folder,'--ros-args','--params-file',str(root/'params.yaml')],
                                      capture_output=True,text=True,timeout=100)
            request['rank_only'] = True
            ranked = run()
            assert ranked.returncode == 0, ranked.stdout + ranked.stderr
            ranked_report = json.loads((root/'result.json').read_text())
            assert [item['index'] for item in ranked_report['candidates']] == [0, 1]
            assert ranked_report['feasible_pairs'] == 1
            assert ranked_report['unique_goals'] == 3
            del request['rank_only']
            completed = run()
            assert completed.returncode==0, completed.stdout+completed.stderr
            report=json.loads((root/'result.json').read_text())
            assert report['prefix_cache_hits'] >= 3, report
            assert report['index'] == 0, 'Later feasible candidate must survive the earlier unreachable goal'
            assert report['motion_cache_hits_by_target']['home_transit'] >= 1, report
            assert report['motion_cache_hits_by_target']['base_transit'] >= 1, report
            assert report['arm_stages']==['scale_carry','scale_hover','scale_place','scale_retreat','scale_regrasp',
                'scale_lift','base_transit','home_transit','carry','hover','place','retreat','home']
            assert len(report['continuous_segments'])==1, 'Do not emit overlapping waypoint groups'
            retreat_index=report['arm_stages'].index('retreat')
            retreat=deserialize_message((root/f'segment-{retreat_index}.cdr').read_bytes(),RobotTrajectory).joint_trajectory
            retreat_x=retreat.points[-1].positions[retreat.joint_names.index(side+'_joint1')]
            assert abs(retreat_x-.295)<1e-4, 'Authored retreat offset must reach the native path for either arm'
            assert report['continuous_segments'][0]['targets']==['base_transit','home_transit','carry']
            withdrawal=deserialize_message((root/'segment-6.cdr').read_bytes(),RobotTrajectory).joint_trajectory
            x_index=withdrawal.joint_names.index(side+'_joint1')
            y_index=withdrawal.joint_names.index(side+'_joint2')
            z_index=withdrawal.joint_names.index(side+'_joint3')
            assert abs(withdrawal.points[0].positions[x_index]-.1)<.001
            assert abs(withdrawal.points[-1].positions[x_index]-.05)<.001
            assert all(abs(p.positions[y_index])<.001 and abs(p.positions[z_index]-.05)<.001
                       for p in withdrawal.points), 'Withdrawal must preserve Y/Z before HOME rotation'
            assert all(all(abs(p.positions[withdrawal.joint_names.index(side+'_joint'+str(i))])<.001
                           for i in (4,5,6)) for p in withdrawal.points), 'Withdrawal must retain tool attitude'
            continuous=deserialize_message((root/'continuous-0.cdr').read_bytes(),RobotTrajectory).joint_trajectory
            times=[p.time_from_start.sec+p.time_from_start.nanosec/1e9 for p in continuous.points]
            assert all(b>a for a,b in zip(times,times[1:]))
            middle=min(range(1,len(continuous.points)-1),key=lambda i: sum(q*q for q in continuous.points[i].positions))
            assert max(abs(q) for q in continuous.points[middle].positions)<.002
            assert any(abs(v)>1e-5 for v in continuous.points[middle].velocities), 'HOME must not be a stopped action boundary'
            graph=report['mtc_graph']['stages']
            read=next(stage for stage in graph if stage['id']=='s6')
            assert read['type']=='ReadMeasurement' and read['operation']=='read_weight'
            assert read['timeout_s']==12 and read['execution']=='external' and read['solved'] is True
            assert 'waypoints' not in read
            final_scene=deserialize_message((root/'final-scene.cdr').read_bytes(),PlanningScene)
            placed=next(obj for obj in final_scene.world.collision_objects if obj.id=='grasp_search_specimen')
            center=placed.pose.position.x+placed.primitive_poses[0].position.x
            assert abs(center-.322)<1e-8, f'detached specimen drifted: {center}'
            assert placed.primitives==attached.primitives
            assert len(placed.primitive_poses)==2
            first,second=placed.primitive_poses
            assert abs(second.position.x-first.position.x)<1e-8
            assert abs(second.position.y-first.position.y-.002)<1e-8
            assert abs(second.position.z-first.position.z-.001)<1e-8
            matrix=final_scene.allowed_collision_matrix
            assert not matrix.entry_values[matrix.entry_names.index('grasp_search_specimen')].enabled[matrix.entry_names.index('cas_scale_pan')]
            for i in range(report['segments']):
                path=deserialize_message((root/f'segment-{i}.cdr').read_bytes(),RobotTrajectory).joint_trajectory
                assert all(joint.startswith(side+'_joint') for joint in path.joint_names)
            # Contact must remain admitted across reattachment until the lift
            # restores checking. A geometric zero-depth callback is insufficient
            # when MoveIt changes attachment transforms by rounding.
            request['mtc']={**spec,'branches':[{**spec['branches'][0],'stages':stages[:11]}]}
            contacted=run()
            assert contacted.returncode==0,contacted.stdout+contacted.stderr
            attached_scene=deserialize_message((root/'final-scene.cdr').read_bytes(),PlanningScene)
            rebound,=attached_scene.robot_state.attached_collision_objects
            obj=rebound.object
            assert abs(obj.pose.position.x+obj.primitive_poses[0].position.x-.022)<1e-8
            assert abs(obj.pose.position.z+obj.primitive_poses[0].position.z)<1e-8, 'Scale settlement offset was carried into regrasp'
            assert obj.primitives==attached.primitives
            assert abs(obj.primitive_poses[1].position.z-obj.primitive_poses[0].position.z-.001)<1e-8
            matrix=attached_scene.allowed_collision_matrix
            assert matrix.entry_values[matrix.entry_names.index('grasp_search_specimen')].enabled[matrix.entry_names.index('cas_scale_pan')]
            request['mtc']=spec
            scene.robot_state.attached_collision_objects=[]
            failed=run()
            assert failed.returncode!=0 and 'Missing specimen on selected TCP' in failed.stderr
    print('both-arm held weigh transfer fixture passed')


if __name__=='__main__':
    main(sys.argv[1])
