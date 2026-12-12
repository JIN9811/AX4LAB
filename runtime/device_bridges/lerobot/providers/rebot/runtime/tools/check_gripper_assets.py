#!/usr/bin/env python3
"""Isolated MoveIt/menu acceptance. ROS domain180 only, no motion clients."""
import json,os,time
from pathlib import Path
import rclpy
from rclpy.node import Node
from moveit_msgs.msg import PlanningScene,PlanningSceneComponents,CollisionObject,AttachedCollisionObject
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene,GetStateValidity
from geometry_msgs.msg import Pose
from shape_msgs.msg import SolidPrimitive
from visualization_msgs.msg import InteractiveMarkerFeedback
from visualization_msgs.srv import GetInteractiveMarkers
from rebot_vr_mock.gripper_assets import AssetConfig,ASSET_IDS
from rebot_vr_mock.gripper_asset_node import make_scene,scene_matches


def main():
    assert os.environ.get('ROS_DOMAIN_ID')=='180','Isolated acceptance domain180 required'
    rclpy.init();node=Node('gripper_asset_acceptance');store=AssetConfig('/tmp/gripper-assets.json')
    query=node.create_client(GetPlanningScene,'/get_planning_scene');apply=node.create_client(ApplyPlanningScene,'/apply_planning_scene')
    validity=node.create_client(GetStateValidity,'/check_state_validity')
    menus=node.create_client(GetInteractiveMarkers,'/gripper_assets/interactive/get_interactive_markers')
    feedback=node.create_publisher(InteractiveMarkerFeedback,'/gripper_assets/interactive/feedback',10)
    for c in (query,apply,validity,menus):assert c.wait_for_service(timeout_sec=15)
    def call(c,r):
        f=c.call_async(r);rclpy.spin_until_future_complete(node,f,timeout_sec=10);assert f.done();return f.result()
    def scene():
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS|PlanningSceneComponents.ROBOT_STATE
        return call(query,req).scene
    def wait(check):
        end=time.monotonic()+12
        while time.monotonic()<end:
            if check():return
            rclpy.spin_once(node,timeout_sec=.05)
        raise AssertionError('Gripper update timed out')
    wait(lambda:ASSET_IDS<={a.object.id for a in scene().robot_state.attached_collision_objects})
    wait(lambda:feedback.get_subscription_count()>0)
    # A pre-existing unrelated payload must survive all four tooling updates.
    diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
    obj=CollisionObject(id='test_payload');obj.header.frame_id='world';obj.pose.orientation.w=1.
    p=Pose();p.orientation.w=1.;p.position.z=2.
    obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.01]*3)];obj.primitive_poses=[p]
    diff.robot_state.attached_collision_objects=[AttachedCollisionObject(link_name='world',object=obj)]
    assert call(apply,ApplyPlanningScene.Request(scene=diff)).success
    records=[]
    for arm in ('left','right'):
        for kind in ('soft','hard'):
            marker=next(m for m in call(menus,GetInteractiveMarkers.Request()).markers if m.name==arm+'_left')
            entry=next(e for e in marker.menu_entries if e.title.endswith(kind.capitalize()+' gripper'))
            message=InteractiveMarkerFeedback(marker_name=marker.name,event_type=InteractiveMarkerFeedback.MENU_SELECT,menu_entry_id=entry.id,client_id='gripper_asset_check')
            message.header.frame_id=marker.header.frame_id;feedback.publish(message)
            wait(lambda:store.read()['arms'][arm]==kind)
            expected=9096 if kind=='soft' else None
            def updated():
                objects={a.object.id:a for a in scene().robot_state.attached_collision_objects}
                assert 'test_payload' in objects
                n=len(objects[arm+'_gripper_left_asset'].object.meshes[0].triangles)
                return n==expected if expected is not None else n!=9096
            wait(updated)
            state=scene().robot_state;state.is_diff=True
            result=call(validity,GetStateValidity.Request(robot_state=state))
            contacts=[(c.contact_body_1,c.contact_body_2,round(c.depth,6))for c in result.contacts]
            records.append(dict(arm=arm,asset=kind,contacts=contacts))
    # A scene-clear affecting one managed object is automatically repaired.
    diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
    obj=CollisionObject(id='left_gripper_left_asset',operation=CollisionObject.REMOVE)
    diff.robot_state.attached_collision_objects=[AttachedCollisionObject(link_name='left_gripper_left',object=obj)]
    assert call(apply,ApplyPlanningScene.Request(scene=diff)).success
    wait(lambda:ASSET_IDS<={a.object.id for a in scene().robot_state.attached_collision_objects})
    store.select('left','soft');store.select('right','soft')
    selected={'left':'soft','right':'soft'}
    wait(lambda:scene_matches(scene().robot_state,selected))
    # Another long-lived scene writer can restore old meshes with identical IDs.
    assert call(apply,ApplyPlanningScene.Request(scene=make_scene({'left':'hard','right':'hard'}))).success
    wait(lambda:scene_matches(scene().robot_state,selected))
    # Confirm actual FCL collision, not only shape names or marker output.
    import numpy as np,xml.etree.ElementTree as E
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.workcell import data_root
    from rebot_vr_mock.grasp_geometry import fk
    state=scene().robot_state;q=dict(zip(state.joint_state.name,state.joint_state.position))
    model=E.fromstring(build_model(data_root()/'vendor',managed_grippers=True)[0]);frames=fk(model,q)
    a=next(a for a in state.attached_collision_objects if a.object.id=='left_gripper_left_asset')
    mesh=a.object.meshes[0];verts=[mesh.vertices[i]for i in mesh.triangles[0].vertex_indices]
    local=np.mean([[v.x,v.y,v.z]for v in verts],axis=0);point=frames[a.link_name]@np.r_[local,1.]
    probe=CollisionObject(id='finger_collision_probe');probe.header.frame_id='world';probe.pose.orientation.w=1.
    p=Pose();p.orientation.w=1.;p.position.x,p.position.y,p.position.z=map(float,point[:3])
    probe.primitives=[SolidPrimitive(type=SolidPrimitive.SPHERE,dimensions=[.003])];probe.primitive_poses=[p]
    diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.world.collision_objects=[probe]
    assert call(apply,ApplyPlanningScene.Request(scene=diff)).success
    result=call(validity,GetStateValidity.Request(robot_state=scene().robot_state))
    contacts=[(c.contact_body_1,c.contact_body_2)for c in result.contacts]
    assert any('finger_collision_probe' in pair and a.object.id in pair for pair in contacts),contacts
    probe.operation=CollisionObject.REMOVE;assert call(apply,ApplyPlanningScene.Request(scene=diff)).success
    print(json.dumps({'ok':True,'menu_switches':records,'payload_preserved':True,'scene_clear_repaired':True,'same_id_stale_mesh_repaired':True,'actual_finger_collision':contacts,'motor_commands':0}))
    node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
