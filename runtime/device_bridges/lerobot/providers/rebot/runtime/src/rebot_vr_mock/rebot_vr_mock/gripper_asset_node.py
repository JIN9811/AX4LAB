"""Replace removable fingers in RViz and MoveIt, never command a joint or motor."""
import json
import time
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile,DurabilityPolicy
from geometry_msgs.msg import Point,Pose
from shape_msgs.msg import Mesh,MeshTriangle
from moveit_msgs.msg import AttachedCollisionObject,CollisionObject,ObjectColor,PlanningScene,PlanningSceneComponents
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene
from std_msgs.msg import String
from visualization_msgs.msg import InteractiveMarker,InteractiveMarkerControl,Marker
from interactive_markers.interactive_marker_server import InteractiveMarkerServer
from interactive_markers.menu_handler import MenuHandler
from .gripper_assets import ARMS,KINDS,AssetConfig,parts,collision_mesh


def scene_matches(state,selection):
    objects={a.object.id:a for a in state.attached_collision_objects}
    for arm in ARMS:
        for jaw in ARMS:
            link=f'{arm}_gripper_{jaw}';a=objects.get(link+'_asset')
            if a is None or a.link_name!=link or len(a.object.meshes)!=1:return False
            v,t=collision_mesh(selection[arm],jaw);mesh=a.object.meshes[0]
            actual=np.array([[p.x,p.y,p.z]for p in mesh.vertices])
            triangles=np.array([p.vertex_indices for p in mesh.triangles])
            if actual.shape!=v.shape or triangles.shape!=t.shape:return False
            if not np.allclose(actual,v,atol=1e-8,rtol=0) or not np.array_equal(triangles,t):return False
            poses=[a.object.pose]+list(a.object.mesh_poses)
            if len(poses)!=2:return False
            for p in poses:
                if any(abs(x)>1e-8 for x in (p.position.x,p.position.y,p.position.z,p.orientation.x,p.orientation.y,p.orientation.z)) or abs(abs(p.orientation.w)-1.)>1e-8:return False
            if f'{arm}_gripper_{"right" if jaw=="left" else "left"}_asset' not in a.touch_links:return False
    return True


def make_scene(selection):
    scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True
    for arm in ARMS:
        for jaw in ARMS:
            link=f'{arm}_gripper_{jaw}'
            obj=CollisionObject(id=link+'_asset',operation=CollisionObject.ADD)
            obj.header.frame_id=link;obj.pose.orientation.w=1.
            vertices,triangles=collision_mesh(selection[arm],jaw)
            obj.meshes=[Mesh(vertices=[Point(x=float(x),y=float(y),z=float(z))for x,y,z in vertices],
                triangles=[MeshTriangle(vertex_indices=list(map(int,t)))for t in triangles])]
            pose=Pose();pose.orientation.w=1.;obj.mesh_poses=[pose]
            # Exactly the same adjacent-finger/body exclusions as the original SRDF.
            touch=[arm+'_'+name for name in ('gripper_left','gripper_right','gripper_end','tcp','gripper_left_asset','gripper_right_asset')]
            scene.robot_state.attached_collision_objects.append(AttachedCollisionObject(link_name=link,object=obj,touch_links=touch))
            color=ObjectColor(id=obj.id);color.color.r=color.color.g=color.color.b=.12;color.color.a=1.
            scene.object_colors.append(color)
    return scene


def make_interactive(arm,jaw,kind):
    marker=InteractiveMarker();marker.header.frame_id=f'{arm}_gripper_{jaw}'
    marker.name=f'{arm}_{jaw}';marker.pose.orientation.w=1.;marker.scale=.12
    control=InteractiveMarkerControl();control.name='gripper_asset';control.orientation.w=1.
    control.interaction_mode=InteractiveMarkerControl.MENU;control.always_visible=True
    for part in parts(kind,jaw):
        mesh=Marker();mesh.type=Marker.MESH_RESOURCE;mesh.action=Marker.ADD
        mesh.mesh_resource='package://rebot_vr_mock/vendor/'+part['mesh']
        mesh.pose.orientation.w=1.;mesh.scale.x=mesh.scale.y=mesh.scale.z=1.
        mesh.color.r,mesh.color.g,mesh.color.b,mesh.color.a=part['color']
        control.markers.append(mesh)
    marker.controls=[control];return marker


class GripperAssetNode(Node):
    def __init__(self):
        super().__init__('gripper_assets')
        self.declare_parameter('config_file','');self.declare_parameter('require_planning_scene',True)
        self.store=AssetConfig(self.get_parameter('config_file').value or None)
        self.required=self.get_parameter('require_planning_scene').value
        self.server=InteractiveMarkerServer(self,'/gripper_assets/interactive')
        self.status=self.create_publisher(String,'/gripper_assets/status',QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene')
        self.query=self.create_client(GetPlanningScene,'/get_planning_scene')
        self.pending=None;self.pending_client=None;self.since=0.;self.applied=None;self.visible=None
        self.last_audit=0.;self.last_error='';self.menus=[];self.ready=False
        self.create_timer(.2,self.tick)

    def select(self,arm,kind):
        try:self.store.select(arm,kind)
        except (OSError,ValueError) as exc:self.get_logger().error(str(exc))

    def present(self,selection):
        self.menus=[]
        for arm in ARMS:
            menu=MenuHandler()
            for kind in KINDS:
                handle=menu.insert(kind.capitalize()+' gripper',callback=lambda _,a=arm,k=kind:self.select(a,k))
                menu.setCheckState(handle,MenuHandler.CHECKED if kind==selection[arm] else MenuHandler.UNCHECKED)
            for jaw in ARMS:
                marker=make_interactive(arm,jaw,selection[arm]);self.server.insert(marker);menu.apply(self.server,marker.name)
            self.menus.append(menu)
        self.server.applyChanges();self.visible=dict(selection)

    def request(self,client,req,callback):
        future=client.call_async(req);self.pending=future;self.pending_client=client;self.since=time.monotonic()
        def done(f):
            if f is not self.pending:return
            self.pending=None
            try:callback(f.result())
            except Exception as exc:self.last_error=str(exc);self.get_logger().error(str(exc))
        future.add_done_callback(done)

    def send(self,selection):
        selection=dict(selection)
        def accepted(response):
            if not response.success:raise RuntimeError('MoveIt rejected gripper assets; retaining previous visuals')
            self.applied=selection;self.last_error='';self.present(selection)
        self.request(self.apply,ApplyPlanningScene.Request(scene=make_scene(selection)),accepted)

    def tick(self):
        try:selection=self.store.read()['arms']
        except (OSError,ValueError) as exc:
            self.last_error=str(exc);return
        now=time.monotonic();ready=self.apply.service_is_ready() and self.query.service_is_ready()
        if self.pending and (not ready or now-self.since>5.):
            future=self.pending;self.pending=None;self.pending_client.remove_pending_request(future);future.cancel();self.applied=None
        if not ready or not self.ready:self.applied=None
        self.ready=ready
        self.status.publish(String(data=json.dumps({'requested':selection,'applied':self.applied,'error':self.last_error})))
        if not ready:
            if not self.required and selection!=self.visible:self.present(selection)
            return
        if self.pending:return
        if now-self.last_audit>=2.:
            self.last_audit=now
            req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
            def audited(response):
                if not scene_matches(response.scene.robot_state,selection):self.applied=None
            self.request(self.query,req,audited)
        elif selection!=self.applied:self.send(selection)

    def destroy_node(self):
        self.server.shutdown();return super().destroy_node()


def main():
    rclpy.init();node=GripperAssetNode()
    try:rclpy.spin(node)
    except KeyboardInterrupt:pass
    finally:
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()
