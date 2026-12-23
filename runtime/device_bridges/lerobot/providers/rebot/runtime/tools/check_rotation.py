"""Isolated actual Pinocchio plugin probe, no CAN or running VR graph input."""
import os,json,time,subprocess,tempfile,argparse
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation as R
import yaml,pinocchio as pin,rclpy
from ament_index_python.packages import get_package_share_directory,get_package_prefix
from sensor_msgs.msg import JointState
from geometry_msgs.msg import PoseStamped
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.mapping import webxr_pose,controller_in_base,XR_TO_ROBOT
from rebot_vr_mock.control import Pose,Clutch
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
os.environ['ROS_DOMAIN_ID']='176';os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE']='LOCALHOST'
share=Path(get_package_share_directory('rebot_vr_mock'));u,s=build_model(share/'vendor')
model=pin.buildModelFromXML(u);data=model.createData();sides=('left','right')
def pose(q,side):
 pin.framesForwardKinematics(model,data,q)
 return data.oMf[model.getFrameId(side+'_base_link')].actInv(data.oMf[model.getFrameId(side+'_tcp')]).copy()
indices={side:[model.joints[model.getJointId(f'{side}_joint{i}')].idx_q for i in range(1,7)] for side in sides}
names=[model.names[i] for i in range(1,model.njoints)]
rows=[]
# Compare all controller-local rotations with independently transformed world delta.
for side,yaw in [('left',np.pi/2),('right',-np.pi/2)]:
 base=R.from_euler('z',yaw);origin=R.from_euler('xyz',[.3,-.4,.2]);home=R.from_euler('xyz',[-.2,.6,.7]);c=Clutch()
 transform=Pose((0.,0.,0.),tuple(base.inv().as_quat()))
 c.engage(controller_in_base(webxr_pose([0,0,0],origin.as_quat()),transform),Pose((.3,0.,.2),tuple(home.as_quat())))
 for axis in range(3):
  updated=origin*R.from_rotvec(np.eye(3)[axis]*.2)
  target=c.update(controller_in_base(webxr_pose([0,0,0],updated.as_quat()),transform))
  expected=base.inv().as_matrix()@XR_TO_ROBOT@(updated*origin.inv()).as_matrix()@XR_TO_ROBOT.T@base.as_matrix()@home.as_matrix()
  err=(R.from_quat(target.quaternion)*R.from_matrix(expected).inv()).magnitude()
  rows.append(dict(stage='mapping',side=side,local_axis=axis,error_deg=float(np.degrees(err))))
config=load_moveit_config(share/'config/seeed')|{'robot_description':u,'robot_description_semantic':s,'command_duration_s':.02}
with tempfile.TemporaryDirectory() as tmp:
 params=Path(tmp)/'params.yaml';params.write_text(yaml.safe_dump({'/**':{'ros__parameters':config}}))
 log=open(Path(tmp)/'ik.log','w');exe=Path(get_package_prefix('rebot_pinocchio_kinematics'))/'lib/rebot_pinocchio_kinematics/pinocchio_pose_bridge'
 proc=subprocess.Popen([str(exe),'--ros-args','--params-file',str(params)],stdout=log,stderr=subprocess.STDOUT)
 rclpy.init();n=rclpy.create_node('rotation_audit');pub=n.create_publisher(JointState,'/joint_states',10)
 targets={side:n.create_publisher(PoseStamped,f'/{side}/target_pose',10) for side in sides};got={}
 subs=[n.create_subscription(JointState,f'/{side}/ik_targets',lambda m,side=side:got.update({side:m}),10) for side in sides]
 def spin(seconds):
  end=time.monotonic()+seconds
  while time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.001)
 try:
  spin(2)
  for start_name,start in [('home',[0.]*6),('bent',[0.,.6,1.0,0.,.3,0.])]:
   for kind in ['base_x','base_y','base_z','joint4','joint5','joint6']:
    for sign in [-1,1]:
     q=pin.neutral(model)
     for side in sides:q[indices[side]]=start
     initial={side:pose(q,side) for side in sides};desired={}
     for side in sides:
      if kind.startswith('base'):
       axis='xyz'.index(kind[-1]);desired[side]=pin.SE3(R.from_rotvec(np.eye(3)[axis]*sign*np.radians(15)).as_matrix()@initial[side].rotation,initial[side].translation)
      else:
       goal=q.copy();j=int(kind[-1])-1;goal[indices[side][j]]+=sign*np.radians(15);desired[side]=pose(goal,side)
     good={side:0 for side in sides};bad={side:0 for side in sides};got.clear();end=time.monotonic()+.65
     while time.monotonic()<end:
      assert proc.poll() is None,(Path(tmp)/'ik.log').read_text()
      stamp=n.get_clock().now().to_msg();js=JointState();js.header.stamp=stamp;js.name=names;js.position=q.tolist();pub.publish(js)
      spin(.002)
      for side in sides:
       msg=PoseStamped();msg.header.stamp=n.get_clock().now().to_msg();msg.header.frame_id=side+'_base_link';p=desired[side]
       msg.pose.position.x,msg.pose.position.y,msg.pose.position.z=map(float,p.translation)
       msg.pose.orientation.x,msg.pose.orientation.y,msg.pose.orientation.z,msg.pose.orientation.w=map(float,R.from_matrix(p.rotation).as_quat());targets[side].publish(msg)
      spin(.01)
      for side,msg in list(got.items()):
       if len(msg.position)==6:q[indices[side]]=msg.position;good[side]+=1
       else:bad[side]+=1
      got.clear()
     for side in sides:
      actual=pose(q,side);goal=desired[side]
      rows.append(dict(stage='IK',start=start_name,target=kind,sign=sign,side=side,good=good[side],bad=bad[side],position_error_mm=float(np.linalg.norm(actual.translation-goal.translation)*1000),rotation_error_deg=float(np.degrees(R.from_matrix(actual.rotation.T@goal.rotation).magnitude())),joints=np.degrees(q[indices[side]]).tolist()))
  args.output.write_text(json.dumps(rows,indent=2)+'\n')
  assert max(r['error_deg'] for r in rows if r['stage']=='mapping')<1e-8
  for row in rows:
   if row['stage']!='IK':continue
   limited=row['start']=='home' and row['target']=='base_y' and row['sign']==-1
   assert row['position_error_mm']<.101,row
   if not limited:assert row['rotation_error_deg']<.1,row
  print('PASS: both mounted bases, 6 mapping and 48 actual IK rotation cases; no motor transport')
 finally:
  proc.terminate();proc.wait(timeout=5);n.destroy_node();rclpy.shutdown();log.close()
