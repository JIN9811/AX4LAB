"""Apply UTM world geometry and then publish matching RViz visuals. No motor IO."""
import copy
import json
import os
from pathlib import Path
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
import numpy as np
from scipy.spatial.transform import Rotation
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile,DurabilityPolicy
from geometry_msgs.msg import Point,Pose,TransformStamped
from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster
from moveit_msgs.msg import AllowedCollisionEntry,CollisionObject,ObjectColor,PlanningScene,PlanningSceneComponents
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene
from shape_msgs.msg import Mesh,MeshTriangle
from std_msgs.msg import Float64,String
from visualization_msgs.msg import Marker,MarkerArray,InteractiveMarker,InteractiveMarkerControl
from interactive_markers.interactive_marker_server import InteractiveMarkerServer
from interactive_markers.menu_handler import MenuHandler
from .utm_scene import UTMSceneModel
from .utm_live import GapState,UTMSerialClient
from .utm_input import GapDialog
from .workcell import load_workcell
from .ax4lab_layout import equipment_pose


def frame_message(parent, child, matrix, stamp):
    msg = TransformStamped()
    msg.header.frame_id, msg.child_frame_id, msg.header.stamp = parent, child, stamp
    pos, rot = msg.transform.translation, msg.transform.rotation
    pos.x, pos.y, pos.z = map(float, matrix[:3, 3])
    rot.x, rot.y, rot.z, rot.w = map(float, Rotation.from_matrix(matrix[:3, :3]).as_quat())
    return msg


def make_scene(model,gap_mm,groups=None):
    scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True
    for group in model.metadata['groups'] if groups is None else groups:
        vertices,triangles=model.collision_mesh(group,gap_mm)
        mesh=Mesh(vertices=[Point(x=float(x),y=float(y),z=float(z)) for x,y,z in vertices],
                  triangles=[MeshTriangle(vertex_indices=list(map(int,tri))) for tri in triangles])
        obj=CollisionObject(id='qm100t_'+group.lower());obj.header.frame_id='world'
        obj.pose.orientation.w=1.
        obj.operation=CollisionObject.ADD;origin=Pose();origin.orientation.w=1.
        obj.meshes=[mesh];obj.mesh_poses=[origin];scene.world.collision_objects.append(obj)
        color=ObjectColor(id=obj.id);color.color.r=color.color.g=color.color.b=.8;color.color.a=.04
        scene.object_colors.append(color)
    return scene


def make_gap_update(model,gap_mm,reference_gap_mm):
    """Keep static geometry; move the rigid crosshead and reshape only bellows."""
    scene=make_scene(model,gap_mm,[g for g in model.metadata['groups'] if g.startswith('Bellows')])
    obj=CollisionObject(id='qm100t_crosshead');obj.header.frame_id='world'
    obj.operation=CollisionObject.MOVE;obj.pose.orientation.w=1.
    # The retained mesh was baked in world coordinates at the last full ADD.
    delta=model.base[:3,2]*(gap_mm-reference_gap_mm)/1000.
    obj.pose.position.x,obj.pose.position.y,obj.pose.position.z=map(float,delta)
    scene.world.collision_objects.append(obj)
    return scene


def make_markers(model,gap_mm):
    array=MarkerArray()
    for i,(group,transform) in enumerate(model.transforms(gap_mm).items()):
        m=Marker();m.header.frame_id='world';m.ns='qm100t';m.id=i
        m.type=Marker.MESH_RESOURCE;m.action=Marker.ADD
        m.mesh_resource='package://rebot_vr_mock/assets/qm100t/'+model.metadata['groups'][group]['visual']
        m.mesh_use_embedded_materials=True
        scales=np.linalg.norm(transform[:3,:3],axis=0)
        m.scale.x,m.scale.y,m.scale.z=map(float,scales)
        m.pose.position.x,m.pose.position.y,m.pose.position.z=map(float,transform[:3,3])
        m.pose.orientation.x,m.pose.orientation.y,m.pose.orientation.z,m.pose.orientation.w=map(float,Rotation.from_matrix(transform[:3,:3]/scales).as_quat())
        m.color.r=m.color.g=m.color.b=m.color.a=1.
        array.markers.append(m)
    return array


def make_interactive(array):
    marker=InteractiveMarker();marker.header.frame_id='world';marker.name='qm100t'
    marker.pose.orientation.w=1.;marker.scale=1.
    control=InteractiveMarkerControl();control.name='utm_menu'
    # RViz MENU also opens on left-click. BUTTON keeps the right-click menu;
    # no BUTTON_CLICK callback is registered, so left-click has no action.
    control.interaction_mode=InteractiveMarkerControl.BUTTON;control.always_visible=True
    control.orientation.w=1.;control.markers=list(array.markers)
    marker.controls=[control]
    return marker


def allow_fixed_floor_contact(matrix):
    """Preserve every existing exemption; permit only the intended static contact."""
    matrix=copy.deepcopy(matrix)
    for name in ('workcell_floor','qm100t_fixed'):
        if name not in matrix.entry_names:
            for row in matrix.entry_values:row.enabled.append(False)
            matrix.entry_names.append(name)
            matrix.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(matrix.entry_names)))
    a,b=[matrix.entry_names.index(name) for name in ('workcell_floor','qm100t_fixed')]
    matrix.entry_values[a].enabled[b]=matrix.entry_values[b].enabled[a]=True
    return matrix


def has_fixed_floor_contact(matrix):
    try:a,b=[matrix.entry_names.index(name) for name in ('workcell_floor','qm100t_fixed')]
    except ValueError:return False
    return matrix.entry_values[a].enabled[b] and matrix.entry_values[b].enabled[a]


class UTMSceneNode(Node):
    def __init__(self):
        super().__init__('qm100t_scene')
        self.declare_parameter('config_file','')
        self.model=UTMSceneModel(config=load_workcell(self.get_parameter('config_file').value or None))
        root=Path(__file__).resolve().parents[3]
        if not (root/'tools').is_dir():root=Path.home()/'.local/state/rebot-vr'
        default_state=root/'.runtime/utm-live'/('domain-'+os.environ.get('ROS_DOMAIN_ID','0')+'.json')
        self.declare_parameter('state_file',str(default_state))
        self.declare_parameter('serial_enabled',True)
        self.declare_parameter('serial_base_url','http://127.0.0.1:7861')
        self.declare_parameter('serial_profile_id','')
        self.state_file=Path(self.get_parameter('state_file').value)
        try:self.live=GapState.load(self.state_file,self.model.gap_mm)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            self.get_logger().warning('Ignoring invalid UTM saved state: '+str(exc))
            self.live=GapState(self.model.gap_mm)
        self.layout_revision=None;self.target_layout_revision=None;self.layout_poll_at=0.;self.gap=self.live.gap;self.visual_gap=None;self.revision=0;self.applied=-1;self.pending=None
        self.mesh_reference_gap=None;self.saved_state=None
        self.was_ready=False;self.needs_acm=True
        self.pending_since=0.;self.request_timeout_s=5.;self.pending_client=None
        self.last_check=0.
        qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.visual=self.create_publisher(MarkerArray,'/utm/visual',qos)
        self.status=self.create_publisher(String,'/utm/status',qos)
        self.apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene')
        self.query=self.create_client(GetPlanningScene,'/get_planning_scene')
        self.server=InteractiveMarkerServer(self,'/utm/interactive')
        self.menu=MenuHandler()
        self.menu.insert('Reconnect',callback=self.reconnect)
        self.menu.insert('Input range (mm)',callback=self.input_range)
        self.dialog=GapDialog(self.state_file.parent/'dialog-cache')
        self.serial=UTMSerialClient(self.get_parameter('serial_base_url').value)
        self.serial_profile=self.get_parameter('serial_profile_id').value
        self.serial_enabled=self.get_parameter('serial_enabled').value
        self.worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix='utm-serial')
        self.serial_future=None;self.next_poll=0.;self.want_reconnect=False;self.next_reconnect=None
        self.serial_reconnect_in_progress=False;self.serial_reconnect_error=''
        self.create_timer(.01,self.poll_serial)
        self.create_subscription(Float64,'/utm/model_gap_mm',self.set_gap,10)
        self.create_timer(.01,self.tick)
        self.static_tf = StaticTransformBroadcaster(self)
        self.moving_tf = TransformBroadcaster(self)
        self.create_timer(.1, self.publish_platen_tf)

    def set_gap(self,msg):
        try:self.live.input_gap(msg.data,calibrate=False)
        except ValueError as exc:
            self.get_logger().warning('UTM model gap rejected: '+str(exc));return
        self.update_gap()

    def update_gap(self):
        if self.live.gap!=self.gap:
            self.gap=self.live.gap;self.revision+=1
        elif self.visual_gap==self.gap:self.save_state()

    def reconnect(self,_feedback):
        self.live.reconnect();self.want_reconnect=True;self.next_poll=0.
        self.serial_enabled=True
        self.get_logger().info('Reconnecting QM100T serial data; retaining the last accepted gap')

    def input_range(self,_feedback):
        try:self.dialog.start(self.gap)
        except OSError as exc:self.get_logger().error('UTM input dialog: '+str(exc))

    def poll_serial(self):
        done,value,error=self.dialog.poll()
        if error:self.get_logger().warning(error)
        if done and value is not None:
            self.live.input_gap(value);self.update_gap()
        now=time.monotonic()
        expired=self.live.expire()
        if self.serial_future is not None and self.serial_future.done():
            future=self.serial_future;self.serial_future=None
            try:snapshot=future.result()
            except Exception as exc:
                transient=isinstance(exc,OSError) and not isinstance(exc,HTTPError)
                if self.serial_reconnect_in_progress or not (transient and self.live.connected):
                    self.live.observe(None);self.live.error=str(exc)
                    if self.serial_reconnect_in_progress:self.serial_reconnect_error=str(exc)
            else:self.live.observe(snapshot)
            if self.live.connected:self.serial_reconnect_error=''
            self.update_gap();self.publish_status()
        elif expired:self.publish_status()
        # A stationary platen can keep reporting the same fresh value. Retry
        # only missing/invalid data, and never override an offline manual gap.
        if not self.serial_enabled or self.live.mode!='serial' or self.live.connected:
            self.next_reconnect=None
        elif self.next_reconnect is None:
            self.next_reconnect=now+60.
        if self.serial_enabled and self.serial_future is None and now>=self.next_poll:
            automatic=self.next_reconnect is not None and now>=self.next_reconnect
            reconnect=self.want_reconnect or automatic
            if reconnect:self.next_reconnect=now+60.
            if automatic:self.get_logger().info('No fresh UTM measurement for 60 s; requesting Reconnect once')
            self.serial_reconnect_in_progress=reconnect
            self.serial_future=self.worker.submit(self.serial.read,self.serial_profile,reconnect=reconnect)
            self.want_reconnect=False;self.next_poll=max(self.next_poll+.05,now+.005)

    def save_state(self):
        if self.visual_gap is None:return
        snapshot=(self.visual_gap,self.live.mode,json.dumps(self.live.references,sort_keys=True))
        if snapshot==self.saved_state:return
        try:
            self.live.save(self.state_file,gap=self.visual_gap);self.saved_state=snapshot
        except OSError as exc:self.get_logger().error('Cannot save UTM gap: '+str(exc))

    def publish_status(self):
        self.status.publish(String(data=json.dumps({'layout_revision':self.layout_revision,'requested_layout_revision':self.target_layout_revision,'gap_mm':self.visual_gap,
            'requested_gap_mm':self.gap,'revision':self.applied,'applied':self.visual_gap is not None,
            'contacts':self.model.contact_points(self.visual_gap) if self.visual_gap is not None else {},
            'placement_calibrated':False,'serial_calibrated':True,
            'serial_connected':self.live.connected,'serial_received_at':self.live.received_at,
            'serial_error':self.serial_reconnect_error or self.live.error,
            'gap_source':self.live.source,'mode':self.live.mode,'profile_id':self.live.profile_id,
            'world_from_utm':self.model.base.tolist(),'source':self.model.config['utm']['placement_source']})))

    def present(self,gap):
        array=make_markers(self.model,gap)
        self.visual.publish(array)
        self.server.insert(make_interactive(array))
        self.menu.apply(self.server,'qm100t');self.server.applyChanges()
        first = self.visual_gap is None
        self.visual_gap=gap
        self.layout_revision=self.target_layout_revision
        self.publish_platen_tf(include_static=first)
        self.save_state();self.publish_status()

    def publish_platen_tf(self, *, include_static=False):
        if self.visual_gap is None:
            return
        stamp = self.get_clock().now().to_msg()
        lower, upper = self.model.platen_frames(self.visual_gap)
        if include_static:
            self.static_tf.sendTransform(frame_message('qm100t_base', 'qm100t_lower_platen', lower, stamp))
        # The saved workcell can relocate the UTM during a session. Publish
        # the accepted mount dynamically so TF follows each layout revision.
        self.moving_tf.sendTransform([
            frame_message('world', 'qm100t_base', self.model.base, stamp),
            frame_message('qm100t_lower_platen', 'qm100t_upper_platen', upper, stamp),
        ])

    def destroy_node(self):
        self.dialog.close();self.worker.shutdown(wait=False,cancel_futures=True)
        self.server.shutdown()
        return super().destroy_node()

    def start_request(self,client,request,on_response):
        future=client.call_async(request)
        self.pending=future;self.pending_client=client;self.pending_since=time.monotonic()

        def done(result):
            if self.pending is not result:return
            self.pending=None
            try:on_response(result.result())
            except Exception as exc:self.get_logger().error(str(exc))
        future.add_done_callback(done)

    def apply_scene(self,gap,revision,matrix=None):
        full=matrix is not None or self.mesh_reference_gap is None
        scene=make_scene(self.model,gap) if full else make_gap_update(self.model,gap,self.mesh_reference_gap)
        if matrix is not None:scene.allowed_collision_matrix=allow_fixed_floor_contact(matrix)

        def accepted(response):
            if not response.success:
                self.needs_acm=True
                raise RuntimeError('MoveIt rejected the UTM scene; previous visual retained')
            if full:self.mesh_reference_gap=gap
            self.applied=revision;self.needs_acm=False
            self.present(gap)
        self.start_request(self.apply,ApplyPlanningScene.Request(scene=scene),accepted)

    def tick(self):
        if self.pending is None and time.monotonic()-self.layout_poll_at>=1.:
            self.layout_poll_at=time.monotonic()
            try:
                item=equipment_pose('utm')
                if item and item[0]!=self.target_layout_revision:
                    self.target_layout_revision=item[0]
                    if not np.allclose(self.model.base,item[1],atol=1e-9):
                        self.model.base=item[1];self.model.config['utm']['placement_source']='ax4lab_layout'
                        self.mesh_reference_gap=None;self.visual_gap=None;self.revision+=1
                    elif self.visual_gap is not None and self.applied==self.revision:self.layout_revision=self.target_layout_revision
                    self.publish_status()
            except ValueError as e:self.get_logger().warning(str(e))
        ready=self.apply.service_is_ready() and self.query.service_is_ready()
        if self.pending is not None and (not ready or time.monotonic()-self.pending_since>=self.request_timeout_s):
            stale=self.pending;self.pending=None
            self.pending_client.remove_pending_request(stale)
            stale.cancel()
            self.applied=-1;self.needs_acm=True
            self.get_logger().warning('UTM scene acknowledgement lost; retrying when MoveIt is ready')
        if not ready:
            self.was_ready=False;return
        if not self.was_ready:
            self.applied=-1;self.needs_acm=True;self.was_ready=True
        if self.pending is not None:return
        audit=time.monotonic()-self.last_check>=2.
        if self.applied==self.revision and not audit:return
        gap,revision=self.gap,self.revision
        if self.needs_acm or audit:
            request=GetPlanningScene.Request()
            request.components.components=(PlanningSceneComponents.ALLOWED_COLLISION_MATRIX
                                           | PlanningSceneComponents.WORLD_OBJECT_NAMES)

            def checked(response):
                self.last_check=time.monotonic()
                matrix=response.scene.allowed_collision_matrix
                expected={'qm100t_'+g.lower() for g in self.model.metadata['groups']}
                present={obj.id for obj in response.scene.world.collision_objects}
                if self.needs_acm or not expected<=present or not has_fixed_floor_contact(matrix):
                    self.apply_scene(self.gap,self.revision,matrix)
                elif self.applied!=self.revision:
                    self.apply_scene(self.gap,self.revision)
            self.start_request(self.query,request,checked)
        else:self.apply_scene(gap,revision)


def main():
    rclpy.init();node=UTMSceneNode()
    try:rclpy.spin(node)
    except KeyboardInterrupt:pass
    finally:
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()
