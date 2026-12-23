"""Record joint bounds while commanding mirrored outward VR motion in mock."""
import json,time,math
from pathlib import Path
import xml.etree.ElementTree as E
from collections import Counter
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from trajectory_msgs.msg import JointTrajectory
from rebot_vr_mock.model import build_model
rclpy.init();n=Node('outward_repro');pos={};status={};violations=[];counts=Counter();series=[]
u,_=build_model(Path('src/rebot_vr_mock/vendor'));model=E.fromstring(u)
bounds={j.get('name'):(float(j.find('limit').get('lower')),float(j.find('limit').get('upper'))) for j in model.findall('joint') if j.find('limit') is not None}
n.create_subscription(JointState,'/joint_states',lambda m:pos.update(zip(m.name,m.position)),10)
def report(m):
 status.clear();status.update(json.loads(m.data))
 for s,c in status['ik'].items():counts[f'{s}:{c}']+=1
def raw(m):
 for p in m.points:
  for name,x in zip(m.joint_names,p.positions):
   lo,hi=bounds[name]
   if not math.isfinite(x) or not lo<=x<=hi:
    if len(violations)<30:violations.append(dict(name=name,value=x,lower=lo,upper=hi,time=time.time()))
n.create_subscription(String,'/vr/status',report,10)
for s in ('left','right'):n.create_subscription(JointTrajectory,f'/{s}_arm_controller/joint_trajectory',raw,10)
pub=n.create_publisher(String,'/vr/input',10)
def spin(d):
 end=time.monotonic()+d
 while time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.003)
def svc(name):
 c=n.create_client(Trigger,name);assert c.wait_for_service(timeout_sec=10)
 f=c.call_async(Trigger.Request());rclpy.spin_until_future_complete(n,f,timeout_sec=5);assert f.result().success,status
seq=time.time_ns()
def packet(s,grip,d,trigger=0.):
 global seq
 seq+=1
 pub.publish(String(data=json.dumps(dict(side=s,seq=seq,timestamp=time.time(),tracking_valid=True,grip=grip,trigger=trigger,frame='webxr',position=[(-1 if s=='left' else 1)*d,0.,0.],quaternion=[0.,0.,0.,1.]))))
spin(2)
initial=dict(pos)
for s in ('left','right'):packet(s,False,0.)
spin(.1);svc('/vr/reset');svc('/vr/arm')
for _ in range(15):
 for s in ('left','right'):packet(s,False,0.)
 spin(.02)
for _ in range(15):
 for s in ('left','right'):packet(s,True,0.)
 spin(.02)
try:
 start=time.monotonic()
 while time.monotonic()-start<24:
  elapsed=time.monotonic()-start
  d=.15*math.sin(elapsed*.8)
  for s in ('left','right'):packet(s,True,d,0. if elapsed<10 else 1.)
  spin(.02);series.append(dict(pos))
  if status.get('mode')=='FAULT':break
 result=dict(initial_positions=initial,status=dict(status),violations=violations,ik_counts=dict(counts),positions=dict(pos),sample_count=len(series),range={k:[min(v[k] for v in series),max(v[k] for v in series)] for k in pos})
 assert not violations,violations
 assert status['mode']=='TELEOP',status
 assert max(pos[s+'_gripper_joint1'] for s in ('left','right'))<.002,pos
 assert all(max(v[s+'_gripper_joint1'] for v in series)>.04 for s in ('left','right')), 'gripper did not open'
 Path('evidence/outward-direct-pose.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
finally:
 for s in ('left','right'):packet(s,False,0.)
 spin(.1);svc('/vr/reset');rclpy.shutdown()
