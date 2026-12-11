"""Contact-only cube pick/place in Isaac domain 75; no USD object teleport/attach."""
import argparse
import json
import math
import os
from pathlib import Path
import time
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from sensor_msgs.msg import JointState
from geometry_msgs.msg import PoseStamped, Pose
from moveit_msgs.srv import GetPositionIK, GetPositionFK, ApplyPlanningScene, GetPlanningScene
from moveit_msgs.msg import (Constraints, JointConstraint, PlanningScene, CollisionObject,
                             AllowedCollisionEntry, PlanningSceneComponents, AttachedCollisionObject)
from moveit_msgs.action import MoveGroup
from control_msgs.action import FollowJointTrajectory
from control_msgs.msg import JointTolerance
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from shape_msgs.msg import SolidPrimitive


def main():
    if os.environ.get('ROS_DOMAIN_ID')!='75':raise RuntimeError('Simulation domain required')
    parser=argparse.ArgumentParser();parser.add_argument('--printer',action='store_true');parser.add_argument('--probe',action='store_true');args=parser.parse_args()
    size=.05 if args.printer else .0256
    rclpy.init();node=Node('isaac_contact_pick_check');state=None;specimen=None;history=[]
    def joint(msg):
        nonlocal state
        state=msg
    def object_state(msg):
        nonlocal specimen
        specimen=msg.pose;history.append([msg.pose.position.x,msg.pose.position.y,msg.pose.position.z])
    node.create_subscription(JointState,'/joint_states',joint,10)
    node.create_subscription(PoseStamped,'/isaac/specimen_pose',object_state,10)
    def wait(future=None,condition=None,timeout=120):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            rclpy.spin_once(node,timeout_sec=.01)
            if future is not None and future.done():return future.result()
            if condition and condition():return
        raise TimeoutError('Physics check timed out')
    wait(condition=lambda:state is not None and specimen is not None,timeout=20)
    start=[specimen.position.x,specimen.position.y,specimen.position.z]
    metadata=json.loads(Path('/sim/printer-specimen.json').read_text()) if args.printer else {}
    support_z=metadata['bed_top_m'] if args.printer else 0.
    assert abs(start[2]-(support_z+size/2))<.004,('Specimen must rest on its support',start)
    report={'backend':'isaac_physx','attachment':False,'start':start,'stages':[]}
    def service(kind,name):
        client=node.create_client(kind,name)
        assert client.wait_for_service(timeout_sec=15),name
        return client
    ik=service(GetPositionIK,'/compute_ik');scene=service(ApplyPlanningScene,'/apply_planning_scene')
    fk=service(GetPositionFK,'/compute_fk')
    getscene=service(GetPlanningScene,'/get_planning_scene')
    move=ActionClient(node,MoveGroup,'/move_action')
    finger=ActionClient(node,FollowJointTrajectory,'/right_gripper_controller/follow_joint_trajectory')
    def perform(client,goal):
        assert client.wait_for_server(timeout_sec=10)
        handle=wait(client.send_goal_async(goal));assert handle.accepted,'Rejected'
        result=wait(handle.get_result_async());assert result.status==4,(result.status,str(result.result.error_code),getattr(result.result,'error_string',''))
        return result.result
    def mark(label):
        row={'stage':label,'object':[specimen.position.x,specimen.position.y,specimen.position.z]}
        report['stages'].append(row);print(json.dumps(row),flush=True)
    def grip(width):
        names=['right_gripper_joint1','right_gripper_joint2']
        current=dict(zip(state.name,state.position))
        goal=FollowJointTrajectory.Goal();goal.trajectory.joint_names=names
        goal.trajectory.points=[JointTrajectoryPoint(positions=[max(0.,current[n]) for n in names]),
                                JointTrajectoryPoint(positions=[width,width],time_from_start=Duration(sec=1))]
        if args.printer and width<.03:
            # A rigid 50 mm specimen stops the jaws before their closing goal.
            # Keep squeeze force; validate actual object lift after this contact.
            goal.goal_tolerance=[JointTolerance(name=n,position=.002) for n in names]
        perform(finger,goal)
    def arm(x,y,z):
        req=GetPositionIK.Request();i=req.ik_request;i.group_name='right_arm';i.ik_link_name='right_tcp'
        i.robot_state.joint_state=state;i.avoid_collisions=True;i.timeout.sec=2
        i.pose_stamped.header.frame_id='world';p=i.pose_stamped.pose
        p.position.x=x;p.position.y=y;p.position.z=z
        p.orientation.w=1.
        if not args.printer:p.orientation.x=-.5;p.orientation.y=.5;p.orientation.z=.5;p.orientation.w=.5
        result=wait(ik.call_async(req));assert result.error_code.val==1,('IK',x,y,z,result.error_code.val)
        if args.probe:return result.solution
        names=['right_joint'+str(j) for j in range(1,7)]
        values=dict(zip(result.solution.joint_state.name,result.solution.joint_state.position))
        goal=MoveGroup.Goal();goal.request.group_name='right_arm';goal.request.allowed_planning_time=10.
        goal.request.num_planning_attempts=3;goal.request.max_velocity_scaling_factor=.3
        goal.request.max_acceleration_scaling_factor=.3;goal.request.start_state.is_diff=True
        goal.request.goal_constraints=[Constraints(joint_constraints=[JointConstraint(joint_name=n,position=values[n],tolerance_above=.001,tolerance_below=.001,weight=1.) for n in names])]
        result=perform(move,goal);assert result.error_code.val==1,result.error_code
    # Explicit specimen contact permissions only for the two finger links.
    current=wait(getscene.call_async(GetPlanningScene.Request(components=PlanningSceneComponents(components=PlanningSceneComponents.ALLOWED_COLLISION_MATRIX | PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS))))
    acm=current.scene.allowed_collision_matrix
    name='isaac_specimen'
    if name not in acm.entry_names:
        acm.entry_names.append(name)
        for row in acm.entry_values:row.enabled.append(False)
        acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
    import xml.etree.ElementTree as ET
    from scene_setup import LAB
    model=ET.parse(LAB/'exports/isaac/robot.urdf')
    finger_links=[]
    for j in model.findall('./joint'):
        if j.get('name') in ('right_gripper_joint1','right_gripper_joint2'):
            link=j.find('child').get('link')
            finger_links.append(link)
            if link not in acm.entry_names:
                acm.entry_names.append(link)
                for row in acm.entry_values:row.enabled.append(False)
                acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
            a,b=acm.entry_names.index(name),acm.entry_names.index(link)
            acm.entry_values[a].enabled[b]=True;acm.entry_values[b].enabled[a]=True
    if not args.printer:
        a,b=acm.entry_names.index(name),acm.entry_names.index('table_top')
        acm.entry_values[a].enabled[b]=True;acm.entry_values[b].enabled[a]=True
    def apply_object(remove=False):
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
        obj=CollisionObject(id=name,operation=CollisionObject.REMOVE if remove else CollisionObject.ADD)
        obj.header.frame_id='world'
        if not remove:
            obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[size]*3)]
            obj.primitive_poses=[specimen]
        diff.world.collision_objects=[obj];diff.allowed_collision_matrix=acm
        assert wait(scene.call_async(ApplyPlanningScene.Request(scene=diff))).success
    def carry(attach):
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
        body=AttachedCollisionObject(link_name='right_tcp',touch_links=finger_links)
        body.object.id=name;body.object.operation=CollisionObject.ADD if attach else CollisionObject.REMOVE
        if attach:
            import numpy as np
            from scipy.spatial.transform import Rotation
            req=GetPositionFK.Request();req.header.frame_id='world';req.fk_link_names=['right_tcp'];req.robot_state.joint_state=state
            result=wait(fk.call_async(req));assert result.error_code.val==1
            tcp=result.pose_stamped[0].pose
            def rotation(p):return Rotation.from_quat([p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w])
            position=rotation(tcp).inv().apply(np.array([specimen.position.x,specimen.position.y,specimen.position.z])-np.array([tcp.position.x,tcp.position.y,tcp.position.z]))
            quat=(rotation(tcp).inv()*rotation(specimen)).as_quat()
            p=Pose();p.position.x,p.position.y,p.position.z=map(float,position)
            p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w=map(float,quat)
            body.object.header.frame_id='right_tcp';body.object.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[size]*3)]
            body.object.primitive_poses=[p]
            # MoveIt ADD attachment atomically removes the same world object.
            # An extra REMOVE in this diff would be a second removal and fail.
        diff.robot_state.attached_collision_objects=[body]
        assert wait(scene.call_async(ApplyPlanningScene.Request(scene=diff))).success
    if any(a.object.id==name for a in current.scene.robot_state.attached_collision_objects):carry(False)
    apply_object()
    x,y=start[:2];z=start[2]
    if args.printer:
        targets=[(x-.08,y,z),(x+.0068,y,z),(x+.0068,y,z+.06),(x-.08,y,z+.06)]
        if args.probe:
            for point in targets:
                arm(*point);print('IK_PASSED',point,flush=True)
            return
        grip(.035)
        arm(*targets[0]);mark('pregrasp')
        arm(*targets[1]);mark('approach')
        grip(.0235);mark('contact');carry(True)
        arm(*targets[2]);mark('lift')
        assert specimen.position.z-start[2]>.04,('No contact lift',report)
        arm(*targets[3]);mark('transfer')
        arm(*targets[2]);arm(*targets[1]);mark('lower')
        grip(.035);mark('release');carry(False);apply_object()
        arm(*targets[0]);mark('retreat')
        wait(condition=lambda:abs(specimen.position.z-start[2])<.004)
    else:
        grip(.03)
        arm(x,y,.08);mark('pregrasp')
        arm(x,y,.006);mark('approach')
        grip(.0119);mark('contact');carry(True)
        arm(x,y,.08);mark('lift')
        assert specimen.position.z-start[2]>.05,('No contact lift',report)
        arm(x+.05,y,.08);mark('transfer')
        arm(x+.05,y,.006);mark('lower')
        grip(.03);mark('release');carry(False);apply_object()
        arm(x+.05,y,.08);mark('retreat')
        wait(condition=lambda:abs(specimen.position.z-start[2])<.004)
        assert math.hypot(specimen.position.x-(x+.05),specimen.position.y-y)<.02,report
    mark('resting');apply_object();report['samples']=len(history)
    Path('/sim/printer-contact-check.json' if args.printer else '/sim/contact-check.json').write_text(json.dumps(report,indent=2));print('CONTACT_PICK_PLACE_PASSED',flush=True)
    node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
