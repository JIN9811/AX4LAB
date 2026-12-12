#!/usr/bin/env python3
"""Isolated MoveIt acceptance: geometry updates and FCL contact, never robot motion."""
import json
import math
import os
import time
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile,DurabilityPolicy
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener, TransformException
from moveit_msgs.msg import AttachedCollisionObject,CollisionObject,PlanningScene,PlanningSceneComponents
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene,GetStateValidity
from geometry_msgs.msg import Pose
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import Float64,String
from visualization_msgs.msg import MarkerArray
from rebot_vr_mock.utm_scene import UTMSceneModel
from rebot_vr_mock.model import demo_positions
from rebot_vr_mock.workcell import data_root


def main():
    if os.environ.get('ROS_DOMAIN_ID')!='176':
        raise RuntimeError('Acceptance requires isolated ROS domain176')
    rclpy.init();node=Node('utm_scene_acceptance');model=UTMSceneModel()
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    received={};markers={};qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
    node.create_subscription(String,'/utm/status',lambda m:received.update(json.loads(m.data)),qos)
    node.create_subscription(MarkerArray,'/utm/visual',lambda m:markers.update(array=m),qos)
    publisher=node.create_publisher(Float64,'/utm/model_gap_mm',10)
    scene=node.create_client(GetPlanningScene,'/get_planning_scene')
    validity=node.create_client(GetStateValidity,'/check_state_validity')
    apply=node.create_client(ApplyPlanningScene,'/apply_planning_scene')
    assert scene.wait_for_service(timeout_sec=30) and validity.wait_for_service(timeout_sec=30)

    def wait(predicate,seconds=20):
        end=time.monotonic()+seconds
        while not predicate() and time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.05)
        assert predicate(),received

    def request(client,message):
        f=client.call_async(message);rclpy.spin_until_future_complete(node,f,timeout_sec=15)
        assert f.done() and f.result() is not None
        return f.result()

    def check_gap(gap):
        publisher.publish(Float64(data=float(gap)));wait(lambda:received.get('gap_mm')==gap and bool(markers))
        msg=GetPlanningScene.Request();msg.components.components=PlanningSceneComponents.WORLD_OBJECT_GEOMETRY
        objects=request(scene,msg).scene.world.collision_objects
        ids={o.id for o in objects}
        assert {'qm100t_'+g.lower() for g in model.metadata['groups']} <= ids
        assert len(markers['array'].markers)==6
        expected=model.collision_mesh('Crosshead',gap)[0]
        obj=next(o for o in objects if o.id=='qm100t_crosshead')
        actual=obj.meshes[0].vertices
        offset=obj.pose.position.z+obj.mesh_poses[0].position.z
        assert abs(min(v.z for v in actual)+offset-expected[:,2].min())<1e-6
        points = model.contact_points(gap)
        def frames_match():
            try:
                for name, point in points.items():
                    t = buffer.lookup_transform('world', 'qm100t_'+name+'_platen', Time())
                    p = t.transform.translation
                    if math.dist([p.x,p.y,p.z], point) > 1e-6:
                        return False
            except TransformException:
                return False
            return True
        wait(frames_match)
        return points

    def contacts(point):
        query=GetStateValidity.Request();query.robot_state.is_diff=True
        attached=AttachedCollisionObject();attached.link_name='world'
        attached.object.header.frame_id='world';attached.object.id='utm_acceptance_probe'
        attached.object.operation=CollisionObject.ADD
        p=Pose();p.orientation.w=1.;p.position.x,p.position.y,p.position.z=map(float,point)
        attached.object.primitives=[SolidPrimitive(type=SolidPrimitive.SPHERE,dimensions=[.003])]
        attached.object.primitive_poses=[p];query.robot_state.attached_collision_objects=[attached]
        result=request(validity,query)
        return [(c.contact_body_1,c.contact_body_2) for c in result.contacts
                if 'utm_acceptance_probe' in (c.contact_body_1,c.contact_body_2)
                and any(n.startswith('qm100t_') for n in (c.contact_body_1,c.contact_body_2))]

    baseline_gap=model.gap_mm
    moved_gap=baseline_gap+100.
    wait(lambda:received.get('gap_mm')==baseline_gap)
    points=check_gap(baseline_gap)
    query=GetStateValidity.Request();query.robot_state.is_diff=True
    baseline=request(validity,query)
    assert baseline.valid,[(c.contact_body_1,c.contact_body_2,c.depth) for c in baseline.contacts]
    ready={f'{side}_joint{i}':float(v) for side in ('left','right')
           for i,v in enumerate(demo_positions(data_root()/'vendor'),1)}

    def robot_check(values):
        query=GetStateValidity.Request();query.robot_state.is_diff=True
        query.robot_state.joint_state.name=list(values)
        query.robot_state.joint_state.position=list(values.values())
        return request(validity,query)

    ready_result=robot_check(ready)
    assert ready_result.valid,[(c.contact_body_1,c.contact_body_2) for c in ready_result.contacts]
    table_collisions=[]
    for side in ('left','right'):
        for q2 in (0.,.6,1.2,1.8,2.4,3.):
            for q3 in (0.,.6,1.2,1.8,2.4,3.):
                result=robot_check(ready|{f'{side}_joint2':q2,f'{side}_joint3':q3})
                if any('table_top' in (c.contact_body_1,c.contact_body_2) and
                       any(n.startswith(side+'_') for n in (c.contact_body_1,c.contact_body_2)) for c in result.contacts):
                    assert not result.valid;table_collisions.append(side);break
            if side in table_collisions:break
        assert side in table_collisions
    lower=contacts(points['lower']);upper=contacts(points['upper'])
    assert lower and upper,(lower,upper)
    middle=[(a+b)/2 for a,b in zip(points['lower'],points['upper'])]
    assert not contacts(middle)
    moved=check_gap(moved_gap)
    assert not contacts(points['upper'])
    assert contacts(moved['upper'])
    publisher.publish(Float64(data=float('nan')))
    end=time.monotonic()+.7
    while time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.05)
    assert received['gap_mm']==moved_gap
    check_gap(baseline_gap)
    # Only in the isolated acceptance domain: exercise recovery after scene loss.
    diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
    diff.world.collision_objects=[CollisionObject(id='qm100t_crosshead',operation=CollisionObject.REMOVE)]
    assert request(apply,ApplyPlanningScene.Request(scene=diff)).success
    names=GetPlanningScene.Request();names.components.components=PlanningSceneComponents.WORLD_OBJECT_NAMES
    wait(lambda:any(o.id=='qm100t_crosshead' for o in request(scene,names).scene.world.collision_objects))
    print(json.dumps({'ok':True,'objects':6,'gap_mm':baseline_gap,'lower_contact':lower,
        'upper_contact':upper,'open_gap_clear':True,'moving_collision_verified':True,
        'platen_tf_verified':True,'nan_rejected':True,'baseline_valid':True,'demo_pose_valid':True,
        'arm_table_collisions_checked':table_collisions,'scene_loss_recovered':True,'motor_commands':0}))
    node.destroy_node();rclpy.shutdown()


if __name__=='__main__':main()
