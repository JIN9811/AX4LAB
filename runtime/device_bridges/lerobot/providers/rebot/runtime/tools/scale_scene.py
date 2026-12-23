#!/usr/bin/env python3
"""Publish CAS scale visuals + MoveIt collision objects. No motor/action clients.
Consumes geometric detector results; never commands robot movement.
"""
import json,sys,copy,time,math,os
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.scale_scene import validated_pose,localization_pose
from rebot_vr_mock.scale_registration import METHOD,validate_registration
from rebot_vr_mock.ax4lab_layout import equipment_pose
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile,DurabilityPolicy
from geometry_msgs.msg import Pose,Point,PoseWithCovarianceStamped
from moveit_msgs.msg import PlanningScene,CollisionObject,ObjectColor,PlanningSceneComponents,AllowedCollisionEntry
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene
from visualization_msgs.msg import Marker,MarkerArray
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String

def pose(t):
    p=Pose();p.position.x,p.position.y,p.position.z=map(float,t[:3,3]);p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w=map(float,Rotation.from_matrix(t[:3,:3]).as_quat());return p

ROBOT_CLEARANCE_ID='cas_scale_robot_clearance'
SUPPORT_PAIRS=(('cas_scale_body','table_top'),(ROBOT_CLEARANCE_ID,'table_top'),
               (ROBOT_CLEARANCE_ID,'grasp_search_specimen'))

def allow_table_support(acm):
    """The clearance shell protects robots; the real pan supports the specimen."""
    acm=copy.deepcopy(acm)
    for name in dict.fromkeys(name for pair in SUPPORT_PAIRS for name in pair):
        if name not in acm.entry_names:
            acm.entry_names.append(name)
            for row in acm.entry_values:row.enabled.append(False)
            acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
    for pair in SUPPORT_PAIRS:
        i,j=[acm.entry_names.index(name) for name in pair]
        acm.entry_values[i].enabled[j]=True;acm.entry_values[j].enabled[i]=True
    return acm

def has_table_support(acm):
    try:pairs=[tuple(acm.entry_names.index(name) for name in pair) for pair in SUPPORT_PAIRS]
    except ValueError:return False
    return all(acm.entry_values[i].enabled[j] and acm.entry_values[j].enabled[i] for i,j in pairs)

class ScaleScene(Node):
    def __init__(self):
        super().__init__('cas_scale_scene');cfg=json.loads((ROOT/'config/scale-scene.json').read_text())
        self.declare_parameter('virtual_status_file','')
        self.declare_parameter('restore_scene','')
        self.virtual_status_file=self.get_parameter('virtual_status_file').value
        if self.virtual_status_file and os.environ.get('ROS_DOMAIN_ID')!='175':raise RuntimeError('Virtual status is allowed only in domain 175')
        self.layout_revision=None;self.target=validated_pose(cfg['x'],cfg['y'],cfg['yaw'],cfg['z']);self.source=cfg['source'];self.revision=0;self.applied=-1;self.pending=False;self.detection_request_id=None;self.last_check=0.
        restore=self.get_parameter('restore_scene').value
        if restore:
            saved=json.loads(Path(restore).read_text());t=np.asarray(saved['world_scale'],float)
            from rebot_vr_mock.scale_registration import planar_parameters
            planar_parameters(t)
            self.target=t;self.source=saved['source'];self.detection_request_id=saved.get('detection_request_id')
        qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.visual=self.create_publisher(MarkerArray,'/scale/visual',qos);self.status=self.create_publisher(String,'/scale/status',qos)
        self.apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene')
        self.query=self.create_client(GetPlanningScene,'/get_planning_scene')
        self.create_subscription(PoseWithCovarianceStamped,'/scale/localized_pose',self.update,10)
        self.create_subscription(String,'/scale/detection',self.detection,10)
        self.data=np.load(ROOT/'assets/cas_mwii_plus_300/preview_mesh.npz')
        self.create_timer(.5,self.tick)
    def update(self,msg):
        try:t=localization_pose(msg,self.get_clock().now().nanoseconds/1e9)
        except ValueError as e:self.get_logger().warning('Scale pose rejected: '+str(e));return
        self.target=t;self.source='localization_input';self.revision+=1
    def detection(self,msg):
        try:
            d=json.loads(msg.data)
            if not d.get('detected') or d.get('observations',0)<3:raise ValueError('Incomplete localization evidence')
            if not 0<=time.time()-d['capture_time']<=30:raise ValueError('Detection expired')
            if d.get('method')==METHOD:validate_registration(d)
            elif d.get('method')=='blue_fascia_metric_pan_v1':
                if not 0<=d['repeatability_spread_m']<=.008 or not 0<=d['yaw_spread_rad']<=math.radians(5):raise ValueError('Unstable detections')
            else:raise ValueError('Unknown localization method')
            state=json.loads(Path(self.virtual_status_file or '/runtime-state/hardware-sink-status.json').read_text())
            if not 0<=time.time()-state['timestamp']<1 or state.get('fault') or state.get('feedback_errors') or any(state.get('tracking',{}).values()):raise ValueError('Robot not healthy and idle; scene retained')
            t=np.asarray(d['world_scale'],float)
            if t.shape!=(4,4) or not np.isfinite(t).all():raise ValueError('Invalid transform')
            yaw=math.atan2(t[1,0],t[0,0]);checked=validated_pose(t[0,3],t[1,3],yaw,t[2,3])
            if not np.allclose(t,checked,atol=1e-6):raise ValueError('Non-planar transform')
            self.target=checked;self.source='fused_cloud_model_registration' if d['method']==METHOD else 'rgbd_geometry_estimate';self.detection_request_id=d['request_id'];self.revision+=1
        except (ValueError,KeyError,TypeError,OSError) as e:self.get_logger().warning('Scale detection rejected: '+str(e))
    def scene(self,t):
        scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True
        for name,primitive,offset in [('body',SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.270,.190,.077]),[0,0,.0385]),('pan',SolidPrimitive(type=SolidPrimitive.CYLINDER,dimensions=[.006,.065]),[.043,0,.080])]:
            o=CollisionObject(id='cas_scale_'+name);o.header.frame_id='world';o.operation=CollisionObject.ADD
            part=t.copy();part[:3,3]=(t@np.r_[offset,1])[:3];o.primitives=[primitive];o.primitive_poses=[pose(part)];scene.world.collision_objects.append(o)
            color=ObjectColor(id=o.id);color.color.r=.7;color.color.g=.75;color.color.b=.8;color.color.a=.06;scene.object_colors.append(color)
        # Local 5 mm robot clearance, without changing measured pan height,
        # specimen release height, or global OMPL padding.
        guard=CollisionObject(id=ROBOT_CLEARANCE_ID);guard.header.frame_id='world'
        guard.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.280,.200,.087]),
                          SolidPrimitive(type=SolidPrimitive.CYLINDER,dimensions=[.016,.070])]
        for offset in ([0,0,.0385],[.043,0,.080]):
            part=t.copy();part[:3,3]=(t@np.r_[offset,1])[:3];guard.primitive_poses.append(pose(part))
        scene.world.collision_objects.append(guard)
        color=ObjectColor(id=guard.id);color.color.a=.02;scene.object_colors.append(color)
        return scene
    def publish(self,t,source,request_id):
        arr=MarkerArray()
        for i in range(len(self.data.files)//3):
            m=Marker();m.header.frame_id='world';m.ns='cas_scale';m.id=i;m.type=Marker.TRIANGLE_LIST;m.action=Marker.ADD;m.pose=pose(t);m.scale.x=m.scale.y=m.scale.z=1.
            m.color.r,m.color.g,m.color.b=map(float,self.data[f'{i}_color']);m.color.a=1.
            m.points=[Point(x=float(v[0]),y=float(v[1]),z=float(v[2])) for v in self.data[f'{i}_v'][self.data[f'{i}_f']].reshape(-1,3)];arr.markers.append(m)
        self.visual.publish(arr)
        pan=(t@np.array([.043,0,.083,1]))[:3].tolist()
        self.status.publish(String(data=json.dumps({'layout_revision':self.layout_revision,'source':source,'world_scale':t.tolist(),'pan_surface_estimated':pan,'placement_calibrated':False,'detector_implemented':True,'detection_request_id':request_id,'pose_methods':['blue_fascia_metric_pan_v1',METHOD]})))
    def tick(self):
        if not self.pending:
            try:
                item=equipment_pose('scale')
                if item and item[0]!=self.layout_revision:
                    self.layout_revision,self.target=item;self.source='ax4lab_layout';self.revision+=1
            except ValueError as e:self.get_logger().warning(str(e))
        if self.pending or not self.apply.service_is_ready() or not self.query.service_is_ready():return
        if self.applied==self.revision and time.monotonic()-self.last_check<2.:return
        t=self.target.copy();revision=self.revision;source=self.source;request_id=self.detection_request_id;self.pending=True
        request=GetPlanningScene.Request();request.components.components=(PlanningSceneComponents.ALLOWED_COLLISION_MATRIX|PlanningSceneComponents.WORLD_OBJECT_NAMES)
        f=self.query.call_async(request)
        def done(f,geometry):
            self.pending=False
            try:
                if not f.result().success:raise RuntimeError('MoveIt rejected scale scene')
                if geometry:
                    self.applied=revision;self.publish(t,source,request_id)
                    self.get_logger().info('Scale collision + visual updated: '+source)
                else:self.get_logger().info('Restored scale/table support contact; geometry unchanged')
            except Exception as e:self.get_logger().error(str(e))
        def queried(f):
            try:
                current=f.result().scene;self.last_check=time.monotonic()
                present={obj.id for obj in current.world.collision_objects}
                geometry=self.applied!=revision or not {'cas_scale_body','cas_scale_pan',ROBOT_CLEARANCE_ID}<=present
                if not geometry and has_table_support(current.allowed_collision_matrix):
                    self.pending=False;return
                scene=self.scene(t) if geometry else PlanningScene(is_diff=True)
                scene.robot_state.is_diff=True
                scene.allowed_collision_matrix=allow_table_support(current.allowed_collision_matrix)
                self.apply.call_async(ApplyPlanningScene.Request(scene=scene)).add_done_callback(lambda result:done(result,geometry))
            except Exception as e:
                self.pending=False;self.get_logger().error(str(e))
        f.add_done_callback(queried)
if __name__=='__main__':
    rclpy.init();n=ScaleScene()
    try:rclpy.spin(n)
    except KeyboardInterrupt:pass
    finally:
        n.destroy_node()
        if rclpy.ok():rclpy.shutdown()
