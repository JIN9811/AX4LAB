#!/usr/bin/env python3
"""Probe real MoveIt planning in domain 175. Never creates an execution client."""
import json,os,sys,time
from pathlib import Path
import numpy as np
import rclpy
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from rclpy.qos import QoSProfile,DurabilityPolicy
from moveit_msgs.srv import GetMotionPlan
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from object_scan_worker import Scanner
from rebot_vr_mock.object_map import surface_samples
from rebot_vr_mock.model import build_model
from rebot_vr_mock.grasp_geometry import fk
import xml.etree.ElementTree as ET

def main():
    if os.environ.get('ROS_DOMAIN_ID')!='175':raise RuntimeError('Virtual domain required')
    rclpy.init();node=rclpy.create_node('object_scan_virtual_probe')
    urdf,_=build_model(ROOT/'src/rebot_vr_mock/vendor', standalone=True);model=ET.fromstring(urdf)
    joints={j.attrib['name']:0. for j in model.findall('joint') if j.attrib['type'] in ('revolute','prismatic','continuous')}
    # Publish virtual home only in domain 175.
    pub=node.create_publisher(JointState,'/joint_states',10)
    def publish():
        m=JointState();m.header.stamp=node.get_clock().now().to_msg();m.name=list(joints);m.position=list(joints.values());pub.publish(m)
    node.create_timer(.05,publish)
    scenes=[]
    node.create_subscription(String,'/scale/status',lambda msg:scenes.append(json.loads(msg.data)),QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
    client=node.create_client(GetMotionPlan,'/plan_kinematic_path')
    end=time.monotonic()+40
    while not client.service_is_ready() and time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.1)
    if not client.service_is_ready():raise RuntimeError('Virtual MoveIt unavailable')
    end=time.monotonic()+2
    while time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.1)
    scanner=object.__new__(Scanner);scanner.node=node;scanner.available_sides=lambda:{'left','right'};scanner.event=lambda *a,**k:None;scanner.state=lambda *a,**k:dict(joints);scanner.planning_state=lambda:dict(joints)
    fixed=fk(model,{})
    scanner.extrinsics={s:np.linalg.inv(fixed[s+'_tcp'])@fixed[s+'_camera_color_optical_frame'] for s in ('left','right')}
    if not scenes:raise RuntimeError('Virtual scale scene unavailable')
    scanner.scene_status=scenes[-1];scanner.plan_client=client;scanner.check=publish;scanner.cancelled=lambda:False
    scanner.surface,scanner.normals=surface_samples();scanner.seen=np.zeros(len(scanner.surface),bool)
    results=[]
    for candidate in scanner.candidates():
        plan=scanner.plan(candidate)
        results.append({'side':candidate['side'],'view':candidate['view'],'attempt':candidate.get('attempt'),
                        'code':1 if plan else None,'points':plan['points'] if plan else 0})
    folder=ROOT/'.runtime/object-tasks';folder.mkdir(parents=True,exist_ok=True)
    (folder/'virtual-moveit-plans.json').write_text(json.dumps({'domain':175,'physical_execution':False,'results':results},indent=2))
    print(json.dumps({'virtual_planning_results':results}),flush=True)
    node.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
