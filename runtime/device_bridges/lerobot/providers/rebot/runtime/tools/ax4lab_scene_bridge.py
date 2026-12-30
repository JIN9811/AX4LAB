#!/usr/bin/env python3
"""Mirror saved AX4LAB equipment into MoveIt; read measured joints; no motion client."""
import json,time,os,urllib.request,threading,fcntl
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import xml.etree.ElementTree as E
from rcl_interfaces.srv import GetParameters
from scipy.spatial.transform import Rotation
import rclpy
from rclpy.node import Node
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src/rebot_vr_mock"))
from rebot_vr_mock.ax4lab_layout import scene_revisions, synchronization_state
from rebot_vr_mock.bed_visual import BedVisualMotion
from rebot_vr_mock.desk_clearance import desk_front_vertices,desk_front_box
from rclpy.qos import QoSProfile,DurabilityPolicy
from geometry_msgs.msg import Pose,Point,TransformStamped
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from visualization_msgs.msg import Marker,MarkerArray
from shape_msgs.msg import Mesh,MeshTriangle,SolidPrimitive
from moveit_msgs.msg import PlanningScene,CollisionObject,ObjectColor,PlanningSceneComponents
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene
from tf2_ros import TransformBroadcaster
from workcell_contacts import fixed_support_contacts
ROOT=Path(__file__).resolve().parents[1];STATE=ROOT/'.runtime/workcell-scene';ASSETS=ROOT/'assets/ax4lab-scene'
BED_PREVIEW=ROOT/'.runtime/grasp-search/bed-preview.json'
def bed_frame(name):
 return f'ax4lab_{name}_bed_preview'


def add_collision_geometry(obj,asset,mesh):
 # cuRobo reads box primitives from the same MoveIt scene. Keep the original
 # object IDs, local origins and support contacts when exposing the front edge.
 solid=None
 if asset in ('desk','foamboard') and mesh.vertices:
  vertices=np.array([(p.x,p.y,p.z) for p in mesh.vertices])
  solid=desk_front_box(asset,vertices)
 if asset!='foamboard' or solid is None:
  obj.meshes=[mesh];origin=Pose();origin.orientation.w=1.;obj.mesh_poses=[origin]
 if solid is not None:
  center,size=solid
  offset=Pose();offset.orientation.w=1.
  offset.position.x,offset.position.y,offset.position.z=map(float,center)
  obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=size.tolist())]
  obj.primitive_poses=[offset]


def atomic(path,d):
 path.parent.mkdir(exist_ok=True,parents=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(d,allow_nan=False));tmp.replace(path)
def pose(t):
 p=Pose();p.position.x,p.position.y,p.position.z=map(float,t[:3,3]);p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w=map(float,Rotation.from_matrix(t[:3,:3]).as_quat());return p
class Bridge(Node):
 def __init__(self):
  super().__init__('ax4lab_environment');self.pool=ThreadPoolExecutor(max_workers=1);self.fetch=None;self.pending=None;self.pending_at=0.;self.revision=None;self.applied=None;self.wanted=None;self.utm={};self.scale={};self.joints={};self.last_read=0.;self.error='Waiting for scene';self.state='connecting';self.meshes={};self.current_ids=set();self.verified=False;self.source_error=None;self.published_revision=None;self.mounts=None;self.robot_model=None;self.mount_pending=None;self.audit_at=0.;self.audit=None
  self.parameters=self.create_client(GetParameters,'/robot_state_publisher/get_parameters')
  self.index=json.loads((ASSETS/'index.json').read_text());self.apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene');self.query=self.create_client(GetPlanningScene,'/get_planning_scene')
  qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
  self.visual=self.create_publisher(MarkerArray,'/ax4lab/environment',qos)
  self.bed_tf=TransformBroadcaster(self)
  self.bed_motion=BedVisualMotion()
  self.beds={}
  self.last_bed_tf=0.
  self.shown_beds={};self.bed_tf_times={};self.applied_poses={}
  self.create_subscription(String,'/utm/status',lambda m:self.receive('utm',m),qos);self.create_subscription(String,'/scale/status',lambda m:self.receive('scale',m),qos)
  self.create_subscription(JointState,'/hardware/joint_states',self.joint_state,10)
  self.create_timer(.25,self.tick)
  self.create_timer(.05,self.draw_beds)
 def receive(self,kind,msg):
  try:setattr(self,kind,json.loads(msg.data))
  except ValueError:pass
 def joint_state(self,m):self.joints={'timestamp':time.time(),'names':list(m.name),'positions':list(m.position)}
 def read(self):
  with urllib.request.urlopen('http://127.0.0.1:8795/api/scene',timeout=3) as r:return json.load(r)
 def refresh_assets(self,layout):
  # A pose-only MOVE keeps the previous mesh in MoveIt even if RViz has
  # switched to the new URI. Re-add just the changed asset groups.
  index=json.loads((ASSETS/'index.json').read_text())
  if index==self.index:return
  for e in layout['entities']:
   asset=e['asset']
   old={part['group']:part['key'] for part in self.index.get(asset,())}
   for part in index.get(asset,()):
    if old.get(part['group'])!=part['key']:
     self.current_ids.discard('ax4lab_'+e['id']+'_'+part['group'])
  keys={part['key'] for parts in index.values() for part in parts}
  self.meshes={key:mesh for key,mesh in self.meshes.items() if key in keys}
  self.index=index
 def geometry(self,key):
  if key not in self.meshes:
   with np.load(ASSETS/(key+'.npz')) as a:
    faces=a['faces']
    vertices=desk_front_vertices(key.split('_',1)[0],a['vertices'],faces)
   self.meshes[key]=Mesh(vertices=[Point(x=float(v[0]),y=float(v[1]),z=float(v[2])) for v in vertices],triangles=[MeshTriangle(vertex_indices=list(map(int,f))) for f in faces])
  return self.meshes[key]
 def build(self,d,bed_only=False):
  scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True;markers=MarkerArray();ids=set()
  for e in d['entities']:
   if e['asset'] not in self.index:continue
   for part in self.index[e['asset']]:
    is_bed=part['group']=='bed_z'
    name='ax4lab_'+e['id']+'_'+part['group'];ids.add(name)
    if bed_only and not is_bed:continue
    t=np.array(e['world_transform']);t[:3,3]+=t[:3,2]*(e['bed_offset_m'] if is_bed else 0)
    obj=CollisionObject(id=name);obj.header.frame_id='world';obj.pose=pose(t)
    if name in self.current_ids:
     if bed_only and self.applied_poses.get(name)==obj.pose:continue
     obj.operation=CollisionObject.MOVE
    else:
     obj.operation=CollisionObject.ADD
     add_collision_geometry(obj,e['asset'],self.geometry(part['key']))
    scene.world.collision_objects.append(obj)
    if bed_only:continue
    c=ObjectColor(id=name);c.color.r=.5;c.color.g=.7;c.color.b=.6;c.color.a=.06;scene.object_colors.append(c)
    m=Marker();m.header.frame_id='world';m.ns='ax4lab_equipment';m.id=len(markers.markers);m.type=Marker.MESH_RESOURCE;m.action=Marker.ADD;m.pose=pose(t);m.scale.x=m.scale.y=m.scale.z=1.;m.mesh_resource='file://'+str(ASSETS/(part['key']+'.dae'));m.mesh_use_embedded_materials=True;m.color.r=m.color.g=m.color.b=m.color.a=1.
    if is_bed:
     m.header.frame_id=bed_frame(e['id']);m.frame_locked=True;m.pose=Pose()
     m.pose.orientation.w=1.
    markers.markers.append(m)
  return scene,markers,ids
 def draw_beds(self,force=False):
  if not self.beds or self.applied is None:return
  revision=self.applied[0]
  saved={name:height for name,(_,_,height,_) in self.beds.items()}
  observed={}
  try:
   preview=json.loads(BED_PREVIEW.read_text())
   if preview['layout_revision']==revision and 0<=time.time()-preview['timestamp']<.8:
    observed={name:value for name,value in preview['bed_down_mm'].items()
              if name in saved and type(value) in (int,float) and 0<=value<=260}
  except (OSError,ValueError,KeyError,TypeError,AttributeError):
   pass
  now=time.monotonic()
  heights=self.bed_motion.update(revision,saved,observed,now)
  stamp=self.get_clock().now().to_msg()
  transforms=[]
  for name,down in heights.items():
   if not force and down==self.shown_beds.get(name) and now-self.bed_tf_times.get(name,0)<1:continue
   matrix,orientation,saved_height,saved_offset=self.beds[name]
   offset=saved_offset+(saved_height-down)/1000
   position=matrix[:3,3]+matrix[:3,2]*offset
   t=TransformStamped()
   t.header.frame_id='world';t.header.stamp=stamp;t.child_frame_id=bed_frame(name)
   t.transform.translation.x,t.transform.translation.y,t.transform.translation.z=map(float,position)
   t.transform.rotation=orientation
   transforms.append(t);self.bed_tf_times[name]=now
  if transforms:self.bed_tf.sendTransform(transforms)
  self.last_bed_tf=now;self.shown_beds=heights

 def tick(self):
  now=time.monotonic()
  if self.mounts is None and self.mount_pending is None and self.parameters.service_is_ready():
   self.mount_pending=self.parameters.call_async(GetParameters.Request(names=['robot_description']))
   def mounts_done(f):
    self.mount_pending=None
    try:
     robot=E.fromstring(f.result().values[0].string_value);self.robot_model=robot;self.mounts={}
     for name,joint in [('bench','table_mount'),('left_arm','left_mount'),('right_arm','right_mount')]:
      o=robot.find(f"joint[@name='{joint}']/origin");t=np.eye(4)
      if o is not None:t[:3,3]=np.fromstring(o.get('xyz','0 0 0'),sep=' ');t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(o.get('rpy','0 0 0'),sep=' ')).as_matrix()
      self.mounts[name]=t
    except Exception as e:self.mounts=None;self.error='Robot frame query: '+str(e)
   self.mount_pending.add_done_callback(mounts_done)
  if self.pending is None and self.audit is None and now-self.audit_at>5 and self.query.service_is_ready():
   self.audit_at=now;request=GetPlanningScene.Request()
   request.components.components=PlanningSceneComponents.WORLD_OBJECT_NAMES|PlanningSceneComponents.ALLOWED_COLLISION_MATRIX
   self.audit=self.query.call_async(request)
   def audit_done(f):
    self.audit=None
    try:
     scene=f.result().scene
     present={o.id for o in scene.world.collision_objects}
     if not self.current_ids<=present:self.current_ids=set();self.applied=None
     elif self.robot_model is not None:
      matrix=scene.allowed_collision_matrix
      if fixed_support_contacts(matrix,self.current_ids,self.robot_model) is not matrix:self.applied=None
    except Exception:pass
   self.audit.add_done_callback(audit_done)
  if self.fetch is None and now-self.last_read>=1:
   self.last_read=now;self.fetch=self.pool.submit(self.read)
  if self.fetch is not None and self.fetch.done():
   try:
    d=self.fetch.result();self.source_error=None
    if self.wanted is None or scene_revisions(d)!=scene_revisions(self.wanted):
     if self.wanted is None or d['revision']!=self.wanted['revision']:self.refresh_assets(d)
     self.wanted=d;self.verified=False
   except Exception as e:self.source_error='Scene source: '+str(e)
   self.fetch=None
  mount_error=None
  wanted=scene_revisions(self.wanted) if self.wanted else None
  if self.mounts and self.wanted:
   for e in self.wanted['entities']:
    if e['id'] in self.mounts and not np.allclose(self.mounts[e['id']],e['world_transform'],atol=1e-6):mount_error='Robot/table mount changed: planning model reload required ('+e['id']+')'
   if not mount_error and self.published_revision!=wanted:
    atomic(STATE/'layout.json',self.wanted);self.published_revision=wanted
  if self.pending is not None and now-self.pending_at>20:
   self.pending.cancel();self.pending=None;self.error='MoveIt acknowledgement timeout';self.state='error'
  if (self.wanted and self.mounts and not mount_error and self.pending is None and
      self.applied!=wanted and self.apply.service_is_ready() and self.query.service_is_ready()):
   self.update_environment(self.wanted)
  applied_layout,applied_beds=self.applied or (None,None)
  wanted_layout,wanted_beds=wanted or (None,None)
  self.state,self.error=synchronization_state(applied_layout,wanted_layout,self.scale,self.utm,self.source_error)
  if self.state=='connected' and applied_beds!=wanted_beds:self.state,self.error='pending','Applying printer beds'
  if not self.apply.service_is_ready():self.state='disconnected';self.error='MoveIt service unavailable'
  if mount_error:self.state='error';self.error=mount_error
  atomic(STATE/'moveit-status.json',{'timestamp':time.time(),'state':self.state,'revision':applied_layout,'source_revision':wanted_layout,'bed_revision':applied_beds,'source_bed_revision':wanted_beds,'objects':sorted(self.current_ids),'message':self.error,'robot_commands':False})
  atomic(STATE/'live.json',{'timestamp':time.time(),'joints':self.joints,'utm':self.utm,'scale':self.scale})
 def update_environment(self,layout):
  # Read the latest matrix so adding furniture contacts does not replace
  # scale, tooling, or specimen collision allowances owned by other nodes.
  revisions=scene_revisions(layout)
  request=GetPlanningScene.Request()
  request.components.components=PlanningSceneComponents.ALLOWED_COLLISION_MATRIX|PlanningSceneComponents.WORLD_OBJECT_NAMES
  future=self.query.call_async(request);self.pending=future;self.pending_at=time.monotonic()
  def matrix_ready(f):
   if self.pending is not f:return
   self.pending=None
   if scene_revisions(self.wanted)!=revisions:return
   try:
    existing=f.result().scene.allowed_collision_matrix
    present={o.id for o in f.result().scene.world.collision_objects}
    missing=not self.current_ids<=present
    self.current_ids.intersection_update(present)
    bed_only=self.applied is not None and self.applied[0]==revisions[0] and bool(self.current_ids) and not missing
    scene,markers,ids=self.build(layout,bed_only=bed_only)
    if not bed_only:
     present={o.id for o in f.result().scene.world.collision_objects}
     for entity in layout['entities']:
      name='observed_'+entity['id']+'_walls'
      if entity['asset']=='printer' and name in present:
       obj=CollisionObject(id=name,operation=CollisionObject.MOVE);obj.header.frame_id='world'
       obj.pose=pose(np.array(entity['world_transform']));scene.world.collision_objects.append(obj)
    matrix=fixed_support_contacts(existing,ids,self.robot_model)
    if matrix is not existing:scene.allowed_collision_matrix=matrix
    apply=self.apply.call_async(ApplyPlanningScene.Request(scene=scene))
    self.pending=apply;self.pending_at=time.monotonic()
    def applied(result):
     if self.pending is not result:return
     self.pending=None
     try:
      if not result.result().success:raise RuntimeError('MoveIt rejected environment')
      self.current_ids=ids;self.applied=revisions;self.error=''
      self.applied_poses={key:value for key,value in self.applied_poses.items() if key in ids}
      self.applied_poses.update({obj.id:obj.pose for obj in scene.world.collision_objects if obj.id in ids})
      self.beds={}
      for e in layout['entities']:
       if e['asset']=='printer':
        t=np.array(e['world_transform'])
        self.beds[e['id']]=(t,pose(t).orientation,e['state']['bed_down_mm'],e['bed_offset_m'])
      self.draw_beds(force=True)
      if not bed_only:self.visual.publish(markers)
      self.get_logger().info(f"Environment applied: layout {revisions[0]}, beds {revisions[1]}")
     except Exception as exc:self.error=str(exc);self.state='error'
    apply.add_done_callback(applied)
   except Exception as exc:self.error=str(exc);self.state='error'
  future.add_done_callback(matrix_ready)
 def destroy_node(self):self.pool.shutdown(wait=False,cancel_futures=True);return super().destroy_node()
def main():
 STATE.mkdir(exist_ok=True,parents=True);lock=open(STATE/'moveit.lock','w')
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:return
 rclpy.init();n=Bridge()
 try:rclpy.spin(n)
 except KeyboardInterrupt:pass
 finally:
  n.destroy_node()
  if rclpy.ok():rclpy.shutdown()
if __name__=='__main__':main()
