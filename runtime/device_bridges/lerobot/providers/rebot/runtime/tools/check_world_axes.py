"""Exercise all six world axes through VR -> IK -> mock JTC -> measured TF.

Requires the isolated domain174 mock graph and no Quest input publisher.
Only /vr/input and mock mode services are used; no hardware transport.
"""
import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
import pinocchio as pin
import rclpy
from ament_index_python.packages import get_package_share_directory
from geometry_msgs.msg import PoseStamped
from rclpy.time import Time
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from tf2_ros import Buffer, TransformListener
from scipy.spatial.transform import Rotation as R
from rebot_vr_mock.model import build_model, demo_positions

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,default=Path('/workspace/evidence/world-axes-live.json'))
parser.add_argument('--position-tolerance-mm',type=float,default=.1)
args=parser.parse_args()
assert os.environ.get('ROS_DOMAIN_ID') == '174', 'isolated mock domain required'
rclpy.init()
node = rclpy.create_node('world_axes_acceptance')
buffer = Buffer()
listener = TransformListener(buffer, node)
status, targets, joints = {}, {}, {}
sides = ('left', 'right')
node.create_subscription(String, '/vr/status', lambda m: status.update(json.loads(m.data)), 10)
node.create_subscription(JointState, '/joint_states', lambda m: joints.update(zip(m.name, m.position)), 10)
for side in sides:
    node.create_subscription(PoseStamped, f'/{side}/target_pose', lambda m,s=side: targets.update({s:m}), 10)
pub = node.create_publisher(String, '/vr/input', 10)
seq = time.time_ns()
rows = []
output = args.output

def spin(seconds):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        rclpy.spin_once(node, timeout_sec=.002)

def pose(side, frame='world'):
    t = buffer.lookup_transform(frame, side+'_tcp', Time()).transform
    return np.array([t.translation.x,t.translation.y,t.translation.z]), R.from_quat([t.rotation.x,t.rotation.y,t.rotation.z,t.rotation.w])

def mode(name):
    client = node.create_client(Trigger, '/vr/'+name)
    assert client.wait_for_service(timeout_sec=5)
    future = client.call_async(Trigger.Request())
    rclpy.spin_until_future_complete(node,future,timeout_sec=3)
    result = future.result()
    node.destroy_client(client)
    assert result and result.success, (name,status)

# Independent explicit world -> XR conversion, rather than using the mapping under test.
def feed(deltas, grip=True, duration=.1):
    global seq
    end = time.monotonic()+duration
    while time.monotonic()<end:
        for side in sides:
            p,rot = deltas[side]
            # XR: right/up/back; robot world: forward/left/up.
            matrix = np.array([[0,-1,0],[0,0,1],[-1,0,0]])
            xr_p = matrix@p
            xr_r = R.from_matrix(matrix@rot.as_matrix()@matrix.T)
            seq += 1
            pub.publish(String(data=json.dumps(dict(side=side,seq=seq,timestamp=time.time(),
                tracking_valid=True,grip=grip,trigger=.5,frame='webxr',
                position=xr_p.tolist(),quaternion=xr_r.as_quat().tolist()))))
        spin(.012)

zero = {s:(np.zeros(3),R.identity()) for s in sides}

def engage():
    feed(zero,False,.15)
    start = {s:pose(s) for s in sides}
    feed(zero,True,.15)
    return start

def move_to(goals,seconds):
    start = engage()
    delta = {s:(goals[s][0]-start[s][0], goals[s][1]*start[s][1].inv()) for s in sides}
    steps = max(1,int(seconds/.04))
    for i in range(1,steps+1):
        f = i/steps
        feed({s:(p*f,R.from_rotvec(rot.as_rotvec()*f)) for s,(p,rot) in delta.items()},duration=.04)
    feed(delta,duration=.8)
    feed(delta,False,.1)

try:
    spin(2)
    assert status.get('backend')=='mock',status
    assert not node.get_publishers_info_by_topic('/hardware/accepted_targets')
    assert all(x.node_name == node.get_name() for x in node.get_publishers_info_by_topic('/vr/input')), 'stop other mock input bridges before this test'
    home = {s:pose(s) for s in sides}
    mode('reset');feed(zero,False,.2);mode('arm');feed(zero,False,.2)
    share = Path(get_package_share_directory('rebot_vr_mock'))
    urdf,_ = build_model(share/'vendor')
    model = pin.buildModelFromXML(urdf); data=model.createData();q=pin.neutral(model)
    for side in sides:
        for i,value in enumerate(demo_positions(share/'vendor'),1):
            q[model.joints[model.getJointId(f'{side}_joint{i}')].idx_q]=value
    pin.framesForwardKinematics(model,data,q)
    demo = {s:(data.oMf[model.getFrameId(s+'_tcp')].translation.copy(),R.from_matrix(data.oMf[model.getFrameId(s+'_tcp')].rotation.copy())) for s in sides}
    # First evaluate the actual folded home; then the official reachable demo pose.
    for stage in ('home','seeed_demo'):
        if stage=='seeed_demo':
            move_to(demo,3)
            print('demo approach errors', {s: [float(np.linalg.norm(pose(s)[0]-demo[s][0])*1000),float(np.degrees((pose(s)[1]*demo[s][1].inv()).magnitude()))] for s in sides},flush=True)
        for kind in ('X','Y','Z','Rx','Ry','Rz'):
            axis = ('xyz'.index(kind[-1].lower()))
            for sign in (-1,1):
                start = engage()
                dp = np.eye(3)[axis]*sign*.02 if len(kind)==1 else np.zeros(3)
                dr = R.from_rotvec(np.eye(3)[axis]*sign*np.radians(5)) if len(kind)>1 else R.identity()
                delta = {s:(dp,dr) for s in sides}
                feed(delta,duration=1.)
                for side in sides:
                    actual_p,actual_r = pose(side)
                    target = targets[side]; t=target.pose
                    base = buffer.lookup_transform('world',side+'_base_link',Time()).transform
                    rb=R.from_quat([base.rotation.x,base.rotation.y,base.rotation.z,base.rotation.w])
                    tp=rb.apply([t.position.x,t.position.y,t.position.z])+[base.translation.x,base.translation.y,base.translation.z]
                    tr=rb*R.from_quat([t.orientation.x,t.orientation.y,t.orientation.z,t.orientation.w])
                    wanted_p=start[side][0]+dp; wanted_r=dr*start[side][1]
                    row=dict(stage=stage,side=side,axis=kind,sign=sign,
                        mapping_position_error_mm=float(np.linalg.norm(tp-wanted_p)*1000),
                        mapping_rotation_error_deg=float(np.degrees((tr*wanted_r.inv()).magnitude())),
                        actual_delta_mm=((actual_p-start[side][0])*1000).tolist(),
                        actual_rotation_world_deg=np.degrees((actual_r*start[side][1].inv()).as_rotvec()).tolist(),
                        tracking_position_error_mm=float(np.linalg.norm(actual_p-wanted_p)*1000),
                        tracking_rotation_error_deg=float(np.degrees((actual_r*wanted_r.inv()).magnitude())),
                        mode=status.get('mode'), ik=status.get('ik'))
                    rows.append(row)
                    print(json.dumps(row),flush=True)
                feed(zero,duration=.7)
                feed(zero,False,.1)
    move_to(home,3)
finally:
    output.write_text(json.dumps(rows,indent=2)+'\n')
    try:
        feed(zero,False,.1);mode('reset')
    finally:
        node.destroy_node();rclpy.shutdown()
assert len(rows)==48
assert max(r['mapping_position_error_mm'] for r in rows)<.1
assert max(r['mapping_rotation_error_deg'] for r in rows)<.1
demo_rows = [row for row in rows if row['stage']=='seeed_demo']
assert max(row['tracking_position_error_mm'] for row in demo_rows)<args.position_tolerance_mm
assert max(row['tracking_rotation_error_deg'] for row in demo_rows)<.01
print('PASS: common-world mapping and measured demo TCP tracking. Home reach limits are recorded separately.',flush=True)
