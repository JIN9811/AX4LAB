#!/usr/bin/env python3
"""On-demand Isaac environment: shared layout, native articulation, read-only joint mirror."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import argparse,json,time,os,signal,sys,fcntl,xml.etree.ElementTree as E
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parent
STATE=RUNTIME_ROOT/'.runtime/workcell-scene';STATE.mkdir(exist_ok=True,parents=True)
isaac_lock=open(STATE/'isaac.lock','w')
try:fcntl.flock(isaac_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:raise SystemExit('Isaac scene is already running')
p=argparse.ArgumentParser();p.add_argument('--headless',action='store_true');p.add_argument('--verify-frames',type=int,default=0);args=p.parse_args()
def report(d):
 d={'timestamp':time.time(),'pid':os.getpid(),**d};tmp=STATE/'isaac-status.tmp';tmp.write_text(json.dumps(d));tmp.replace(STATE/'isaac-status.json')
report({'state':'starting','revision':None})
original_hook=sys.excepthook
def failure_hook(kind,error,trace):
 report({'state':'error','revision':None,'message':str(error)})
 original_hook(kind,error,trace)
 if 'app' in globals():app.close()
sys.excepthook=failure_hook
from isaacsim import SimulationApp
app=SimulationApp({'headless':args.headless,'width':1100,'height':750,'anti_aliasing':0,'renderer':'RaytracedLighting'})
import omni.usd,omni.timeline
from pxr import Usd,UsdGeom,UsdLux,UsdPhysics,UsdUtils,Gf
from scipy.spatial.transform import Rotation
from layout import transforms
from bed_calibration import bed_offset_m
from scene_data import validate_fixed_mounts
from utm_geometry import group_z_transform
context=omni.usd.get_context();context.new_stage();stage=context.get_stage()
UsdGeom.SetStageMetersPerUnit(stage,1);UsdGeom.SetStageUpAxis(stage,'Z')
world=UsdGeom.Xform.Define(stage,'/World');stage.SetDefaultPrim(world.GetPrim())
robot_path=str(ROOT/json.loads((ROOT/'exports/isaac/import-result.json').read_text())['robot_usd'])
robot=UsdGeom.Xform.Define(stage,'/World/Robot');robot.GetPrim().GetReferences().AddReference(robot_path)
light=UsdLux.DomeLight.Define(stage,'/World/Lighting');light.CreateIntensityAttr(700)
physics=UsdPhysics.Scene.Define(stage,'/World/Physics');physics.CreateGravityDirectionAttr(Gf.Vec3f(0,0,-1));physics.CreateGravityMagnitudeAttr(9.81)
# Each equipment root references immutable meshes. The two printers share USD assets.
utm_meta=json.loads((ROOT/'assets/utm.json').read_text());utm_kin=json.loads((ROOT/'assets/utm-kinematics.json').read_text());utm_gap=None
entities={};revision=None;bed_revision=None;last_sync=0.;last_q=None;last_live_time=0.;stop=False
urdf=E.parse(ROOT/'exports/isaac/robot.urdf').getroot();joints=[];home={}
for state in E.parse(ROOT/'exports/workcell.srdf').getroot().findall('group_state'):
 if 'home' in state.get('name','').lower():
  for j in state.findall('joint'):home[j.get('name')]=float(j.get('value').split()[0])
for j in urdf.findall('joint'):
 origin=j.find('origin');t=np.eye(4)
 if origin is not None:t[:3,3]=np.fromstring(origin.get('xyz','0 0 0'),sep=' ');t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
 axis=j.find('axis');mimic=j.find('mimic')
 joints.append({'name':j.get('name'),'type':j.get('type'),'parent':j.find('parent').get('link'),'child':j.find('child').get('link'),'t':t,'axis':np.fromstring(axis.get('xyz') if axis is not None else '1 0 0',sep=' '),'mimic':None if mimic is None else dict(mimic.attrib)})
def set_matrix(prim,t):
 x=UsdGeom.Xformable(prim);x.MakeMatrixXform().Set(Gf.Matrix4d(*t.T.ravel().tolist()))
link_names={link.get('name') for link in urdf.findall('link')}
link_prims={p.GetName():p for p in stage.Traverse() if str(p.GetPath()).startswith('/World/Robot/Geometry/world') and p.GetName() in link_names and p.IsA(UsdGeom.Xform)}
def apply_joints(values):
 q=home|values;tf={'world':np.eye(4)};pending=list(joints)
 while pending:
  changed=False
  for j in pending[:]:
   if j['parent'] not in tf:continue
   v=q.get(j['name'],0.);m=j['mimic']
   if m:v=q.get(m['joint'],0.)*float(m.get('multiplier',1))+float(m.get('offset',0))
   motion=np.eye(4)
   if j['type'] in ('revolute','continuous'):motion[:3,:3]=Rotation.from_rotvec(j['axis']*v).as_matrix()
   elif j['type']=='prismatic':motion[:3,3]=j['axis']*v
   tf[j['child']]=tf[j['parent']]@j['t']@motion;pending.remove(j);changed=True
  if not changed:raise RuntimeError('Unresolved URDF joint tree')
 for link,t in tf.items():
  prim=link_prims.get(link)
  if prim:
   # Native importer may nest links or flatten them. Author local transforms
   # against the actual USD parent so finger/arm poses follow either layout.
   parent=prim.GetParent().GetName()
   set_matrix(prim,np.linalg.inv(tf[parent])@t if parent in link_prims else t)
def update_utm(d):
 global utm_gap
 gap=d.get('gap_mm')
 if gap is None or gap==utm_gap:return
 for kind in ('parts','collisions'):
  for i,p in enumerate(utm_meta[kind]):
   group=p['group']
   if group!='Fixed':
    z,scale=group_z_transform(utm_kin,gap,group)
    t=np.eye(4);t[2,2]=scale;t[2,3]=z;set_matrix(stage.GetPrimAtPath(f'/World/utm/{kind}/{kind}_{i:04d}'),t)
 utm_gap=gap

def update_layout(d):
 global revision,bed_revision
 tf=transforms(d)
 expected={name:next(j['t'] for j in joints if j['name']==joint) for name,joint in [('bench','table_mount'),('left_arm','left_mount'),('right_arm','right_mount')]}
 validate_fixed_mounts([{**e,'world_transform':tf[e['id']]} for e in d['entities']],expected)
 for e in d['entities']:
  if e['id'] in ('bench','left_arm','right_arm'):continue
  name=e['id'];x=UsdGeom.Xform.Define(stage,'/World/'+name)
  if name not in entities:x.GetPrim().GetReferences().AddReference(str(ROOT/'exports/assets'/e['asset']/'model.usdc'));entities[name]=e['asset']
  set_matrix(x.GetPrim(),tf[name])
  if e['asset']=='printer':
   idx=json.loads((ROOT/'exports/assets/printer/index.json').read_text())
   for kind,parts in idx.items():
    for i,part in enumerate(parts):
     if part.get('link')=='bed_z':
      t=np.eye(4);t[2,3]=bed_offset_m(e);set_matrix(stage.GetPrimAtPath(f'/World/{name}/{kind}/{kind}_{i:04d}'),t)
 revision=d['revision']
 bed_revision=d.get('bed_revision',0)
 world.GetPrim().SetCustomDataByKey('ax4labSceneRevision',revision)
 world.GetPrim().SetCustomDataByKey('ax4labBedRevision',bed_revision)
apply_joints({})
update_layout(json.loads((STATE_ROOT/'layout.json').read_text()))
# Set a usable camera; keep simulation paused for measured-pose viewing.
try:
 from isaacsim.core.utils.viewports import set_camera_view
 set_camera_view(eye=[-2.0,-3.,2.0],target=[.3,-.2,.2])
except ImportError:pass
def export_stage():
 update_utm({'gap_mm':utm_kin['calibrated_gap_mm']})
 out=ROOT/'exports/isaac/workcell.usda';stage.GetRootLayer().Export(str(out))
 exported=Usd.Stage.Open(str(out));layer=exported.GetRootLayer();UsdUtils.ModifyAssetPaths(layer,lambda p:os.path.relpath(p,out.parent) if os.path.isabs(p) else p);layer.Save()
export_stage()
articulations=[str(x.GetPath()) for x in stage.Traverse() if x.HasAPI(UsdPhysics.ArticulationRootAPI)]
metrics={'entities':list(entities),'articulation_roots':articulations,'joint_count':sum(x.IsA(UsdPhysics.RevoluteJoint) or x.IsA(UsdPhysics.PrismaticJoint) for x in stage.Traverse()),'robot_commands':False,'mode':'read_only_twin'}
def stopped(*_):
 global stop
 stop=True
signal.signal(signal.SIGTERM,stopped);signal.signal(signal.SIGINT,stopped)
frames=0
try:
 while app.is_running() and not stop:
  now=time.monotonic()
  if now-last_sync>=.25:
   last_sync=now
   try:
    d=json.loads((STATE_ROOT/'layout.json').read_text())
    if (d['revision'],d.get('bed_revision',0))!=(revision,bed_revision):update_layout(d);export_stage()
    live=json.loads((STATE/'live.json').read_text()) if (STATE/'live.json').exists() else {};j=live.get('joints',{})
    live_utm=live.get('utm',{})
    if live_utm.get('layout_revision')==revision:update_utm(live_utm)
    fresh=0<=time.time()-j.get('timestamp',0)<2
    if fresh and j.get('positions')!=last_q and not omni.timeline.get_timeline_interface().is_playing():
     apply_joints(dict(zip(j['names'],j['positions'])));last_q=j['positions'];last_live_time=j['timestamp']
    report({'state':'connected','revision':revision,'bed_revision':bed_revision,'measured_joints_fresh':fresh,'last_joint_timestamp':last_live_time,**metrics})
   except (OSError,ValueError,KeyError) as e:report({'state':'error','revision':revision,'bed_revision':bed_revision,'message':str(e),**metrics})
  app.update();frames+=1
  if args.verify_frames and frames>=args.verify_frames:break
  # Viewing does not need a busy render loop. No physics or robot command producer.
  time.sleep(.03 if not args.headless else .01)
 if args.verify_frames:
  (STATE_ROOT/'evidence/isaac-scene-check.json').write_text(json.dumps({'timestamp':time.time(),'revision':revision,'bed_revision':bed_revision,'frames':frames,'native_load':True,**metrics},indent=2))
finally:
 report({'state':'standby','revision':revision,'bed_revision':bed_revision,'verified':frames>0,**metrics});app.close()
