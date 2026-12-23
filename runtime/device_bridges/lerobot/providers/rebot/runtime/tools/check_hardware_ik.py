"""Isolated ROS76 acceptance of measured-model IK; no CAN or motor process."""
import json,os,time,tempfile,subprocess,xml.etree.ElementTree as E
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
import yaml,rclpy
from ament_index_python.packages import get_package_share_directory,get_package_prefix
from sensor_msgs.msg import JointState
from geometry_msgs.msg import PoseStamped
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.hardware_observation import positions_to_joints


def fk(root,values,side):
    poses={'world':np.eye(4)};remaining=list(root.findall('joint'))
    while remaining:
        pending=[]
        for j in remaining:
            parent=j.find('parent').get('link')
            if parent not in poses:pending.append(j);continue
            t=np.eye(4);origin=j.find('origin')
            if origin is not None:
                t[:3,3]=np.fromstring(origin.get('xyz','0 0 0'),sep=' ')
                t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
            axis=j.find('axis');q=values.get(j.get('name'),0.)
            if j.get('type')=='revolute':t[:3,:3]=t[:3,:3]@Rotation.from_rotvec(np.fromstring(axis.get('xyz'),sep=' ')*q).as_matrix()
            elif j.get('type')=='prismatic':t[:3,3]+=t[:3,:3]@np.fromstring(axis.get('xyz'),sep=' ')*q
            poses[j.find('child').get('link')]=poses[parent]@t
        if len(pending)==len(remaining):raise RuntimeError('Unresolved model')
        remaining=pending
    return np.linalg.inv(poses[side+'_base_link'])@poses[side+'_tcp']


def main():
    os.environ['ROS_DOMAIN_ID']='76';os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE']='LOCALHOST'
    share=Path(get_package_share_directory('rebot_vr_mock'));u,s=build_model(share/'vendor');root=E.fromstring(u)
    for c in root.findall('ros2_control'):root.remove(c)
    config=load_moveit_config(share/'config/seeed')|{'robot_description':E.tostring(root,encoding='unicode'),'robot_description_semantic':s,
            'command_duration_s':.01,'measured_hardware_model':True}
    with tempfile.TemporaryDirectory() as tmp:
        params=Path(tmp)/'params.yaml';params.write_text(yaml.safe_dump({'/**':{'ros__parameters':config}}))
        log=open(Path(tmp)/'ik.log','w')
        exe=Path(get_package_prefix('rebot_pinocchio_kinematics'))/'lib/rebot_pinocchio_kinematics/pinocchio_pose_bridge'
        proc=subprocess.Popen([str(exe),'--ros-args','--params-file',str(params)],stdout=log,stderr=subprocess.STDOUT)
        rclpy.init();n=rclpy.create_node('physical_ik_acceptance');states=n.create_publisher(JointState,'/joint_states',1)
        publishers={side:n.create_publisher(PoseStamped,f'/{side}/target_pose',1) for side in ('left','right')};received={side:[] for side in publishers}
        subs=[n.create_subscription(JointState,f'/{side}/ik_targets',lambda m,side=side:received[side].append(m),10) for side in publishers]
        raw={'left':[-.04,.0023,-.00085,.0071,-.026,-.0089,.05], 'right':[-.0445,.00094,.01236,-.03187,-.06473,.01312,.318]}
        values={}
        for side,q in raw.items():names,positions=positions_to_joints(side,q);values.update(zip(names,positions))
        poses={side:fk(root,values,side) for side in publishers}
        def run(seconds,missing_fingers=False):
            end=time.monotonic()+seconds
            while time.monotonic()<end:
                assert proc.poll() is None,'IK process died'
                js=JointState();js.header.stamp=n.get_clock().now().to_msg()
                for name,q in values.items():
                    if missing_fingers and 'gripper' in name:continue
                    js.name.append(name);js.position.append(q)
                states.publish(js)
                for side,t in poses.items():
                    p=PoseStamped();p.header.stamp=js.header.stamp;p.header.frame_id=side+'_base_link'
                    p.pose.position.x,p.pose.position.y,p.pose.position.z=map(float,t[:3,3])
                    p.pose.orientation.x,p.pose.orientation.y,p.pose.orientation.z,p.pose.orientation.w=map(float,Rotation.from_matrix(t[:3,:3]).as_quat())
                    publishers[side].publish(p)
                rclpy.spin_once(n,timeout_sec=.01);time.sleep(.005)
        try:
            deadline=time.monotonic()+20
            while time.monotonic()<deadline and not (states.get_subscription_count() and all(p.get_subscription_count() for p in publishers.values())):
                assert proc.poll() is None,'IK process failed during startup'
                rclpy.spin_once(n,timeout_sec=.05)
            assert states.get_subscription_count() and all(p.get_subscription_count() for p in publishers.values()),'IK subscriptions not ready'
            run(3)
            good=[m for m in received['left'] if len(m.position)==6]
            assert good,'No valid physical IK for measured boundary-offset home'
            assert max(abs(q-values[name]) for m in good for name,q in zip(m.name,m.position))<=.01000001
            assert any(len(m.position)==6 for m in received['right']), 'Unchanged known home contact could not hold/recover'
            run(.3,True);received['left'].clear();run(.3,True)
            assert received['left'] and all(not m.position for m in received['left']), 'Missing finger feedback did not expire collision state'
            received['left'].clear();run(.5)
            assert any(len(m.position)==6 for m in received['left']),'Did not recover from fresh complete state'
            result={'passed':True,'physical_boundary_seed':True,'actual_measured_step_limit':True,
                'known_home_contact_can_hold':True,'missing_fingers_expire':True,'recovery':True,'no_motor_process':True,'valid_samples':len(good)}
            print(json.dumps(result));Path('/workspace/evidence/hardware-ik-validation.json').write_text(json.dumps(result,indent=2)+'\n')
        finally:
            proc.terminate();proc.wait(timeout=5);n.destroy_node();rclpy.shutdown();log.close()
            print((Path(tmp)/'ik.log').read_text()[-500:])

if __name__=='__main__':main()
