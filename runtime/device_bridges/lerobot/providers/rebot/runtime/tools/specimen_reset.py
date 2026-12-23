"""Clickable specimen cleanup in MoveIt. No motor/torque/action commands."""
import copy
import hashlib
import time
import threading
from collections import deque
from specimen_scene_cache import SpecimenSceneCache, compact_scene
from specimen_cleanup_timing import CleanupTiming, cleanup_phase
from std_srvs.srv import Trigger
from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import SetParametersAtomically
from grasp_display_capture import restore_display
import numpy as np
from scipy.spatial.transform import Rotation
from rebot_vr_mock.specimen_visual import attached_cloud
from rclpy.serialization import serialize_message
from moveit_msgs.srv import GetPlanningScene,ApplyPlanningScene
from moveit_msgs.msg import PlanningScene,PlanningSceneComponents,AttachedCollisionObject,CollisionObject
from visualization_msgs.msg import InteractiveMarker,InteractiveMarkerControl,Marker
from interactive_markers.menu_handler import MenuHandler
from rebot_vr_mock.gripper_assets import payload_attachments
from grasp_search_surfaces import NAMES, read_json

SPECIMEN='grasp_search_specimen'
MARKER='specimen_reset'
COMPONENTS=PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS|PlanningSceneComponents.WORLD_OBJECT_GEOMETRY

def find_specimen(scene):
    for attached in scene.robot_state.attached_collision_objects:
        if attached.object.id==SPECIMEN:return attached.object,attached.link_name
    for obj in scene.world.collision_objects:
        if obj.id==SPECIMEN:return obj,None
    return None,None

class SpecimenReset:
    def init_specimen_reset(self,group):
        self.tracking_epoch=str(time.time_ns())
        self.specimen_link=None
        self.specimen_query=None;self.specimen_generation=0;self.specimen_marker_key=None
        self.attached_visual=None;self.specimen_world=None
        self.scene_has_payload=None
        self.cloud_source=None
        self._pending_legacy_cloud=not restore_display(self) and (self.a.output/'visualization-cloud.npz').is_file()
        self.specimen_menu=MenuHandler()
        self.specimen_menu.insert('Clear task specimen (no robot motion)',callback=lambda feedback:self.command('reset_specimen'))
        self.create_service(Trigger,'/grasp_search/complete_specimen',self.complete_specimen,callback_group=group)
        self.create_service(Trigger,'/grasp_search/prepare_pick',self.prepare_pick,callback_group=group)
        self.create_service(SetParametersAtomically,'/grasp_search/prepare_empty_pick',
                            self.prepare_empty_pick,callback_group=group)
        self.create_service(Trigger,'/grasp_search/reset_specimen',self.reset_specimen_service,callback_group=group)
        self.specimen_cache=SpecimenSceneCache();self.specimen_cache_lock=threading.RLock()
        self.specimen_initialized=False;self.specimen_source=None;self.specimen_seen_source=None
        self.specimen_query_at=0.;self.specimen_retry_at=0.;self.specimen_visual_key=None
        self.specimen_updates=deque(maxlen=64);self.specimen_overflow=False
        # Reliable diffs, plus one snapshot at startup / MoveGroup reconnect.
        self.specimen_subscription=self.create_subscription(PlanningScene,'/monitored_planning_scene',
            self.receive_specimen_scene,20,callback_group=group)
        self.create_timer(.25,self.refresh_specimen_marker,callback_group=group)

    def receive_specimen_scene(self,scene):
        compact=compact_scene(scene)
        with self.specimen_cache_lock:
            self.specimen_cache.apply(compact)
            if self.specimen_query is not None:
                if len(self.specimen_updates)==self.specimen_updates.maxlen:self.specimen_overflow=True
                self.specimen_updates.append(compact)

    def refresh_specimen_marker(self):
        # Never occupy executor threads behind a command that is awaiting ROS.
        if self.busy or not self.lock.acquire(blocking=False):return
        try:
            with self.specimen_cache_lock:
                self._refresh_specimen_marker()
        finally:self.lock.release()

    def _refresh_specimen_marker(self):
        now=time.monotonic()
        # Discovery is cheap and independent of robot/geometry payload size.
        if now>=self.specimen_query_at:
            self.specimen_source=tuple(sorted(bytes(p.endpoint_gid) for p in
                self.get_publishers_info_by_topic('/monitored_planning_scene')))
            self.specimen_query_at=now+2.
        if self.specimen_query is not None:
            if now-self.specimen_query_started>5.:
                self.pick_scene.remove_pending_request(self.specimen_query)
                self.specimen_query.cancel();self.specimen_query=None
                self.specimen_updates.clear();self.specimen_initialized=False
                self.specimen_retry_at=now+2.
            return
        if (not self.specimen_initialized or self.specimen_source!=self.specimen_seen_source):
            if self.busy or now<self.specimen_retry_at or not self.pick_scene.service_is_ready():return
            request=GetPlanningScene.Request();request.components.components=COMPONENTS
            source=self.specimen_source;generation=self.specimen_generation
            self.specimen_updates.clear();self.specimen_overflow=False
            future=self.pick_scene.call_async(request);self.specimen_query=future;self.specimen_query_started=now
            def finished(f):
                with self.specimen_cache_lock:
                    if self.specimen_query is not f:return
                    try:
                        if generation!=self.specimen_generation or self.specimen_overflow:
                            self.specimen_initialized=False;return
                        cache=SpecimenSceneCache();cache.apply(compact_scene(f.result().scene))
                        for update in self.specimen_updates:cache.apply(update)
                        self.specimen_cache=cache;self.specimen_initialized=True;self.specimen_seen_source=source
                    except Exception as exc:
                        self.get_logger().warning('Specimen snapshot: '+str(exc))
                        self.specimen_initialized=False;self.specimen_retry_at=time.monotonic()+2.
                    finally:self.specimen_query=None;self.specimen_updates.clear()
            future.add_done_callback(finished)
            return
        if self.busy:return
        self.scene_has_payload=bool(self.specimen_cache.payload_ids)
        obj,link=self.specimen_cache.specimen()
        self.specimen_link=link
        if self._pending_legacy_cloud:
            if obj is not None and not self.scene_points:restore_display(self,recover_object=True)
            self._pending_legacy_cloud=False
        # Transform only when geometry/capture changes; TF handles joint motion.
        key=(None if obj is None else serialize_message(obj),link,
             id(self.scene_points),id(self.scene_target),id(self.specimen_world))
        if key!=self.specimen_visual_key:
            self.update_attached_visual(obj,link);self.draw_specimen_marker(obj,link)
            self.specimen_visual_key=key

    def update_attached_visual(self,obj,link):
        if obj is None or link is None:
            self.attached_visual=None;return
        if not self.scene_points or not any(self.scene_target):return
        def transform(p):
            q=p.orientation;quat=np.array([q.x,q.y,q.z,q.w]);t=np.eye(4)
            if np.linalg.norm(quat)>0:t[:3,:3]=Rotation.from_quat(quat).as_matrix()
            t[:3,3]=[p.position.x,p.position.y,p.position.z];return t
        if len(obj.primitive_poses)!=1:return
        t=transform(obj.pose)@transform(obj.primitive_poses[0])
        xyz=attached_cloud(self.scene_points,self.scene_target,t,getattr(self,'specimen_world',None))
        colors=[c for c,selected in zip(self.scene_colors,self.scene_target) if selected]
        with self.publish_lock:self.attached_visual=(obj.header.frame_id or link,xyz.tolist(),colors)
        if self.candidates:self.clear_candidates()
        self.preview_paths=[];self.reports=[]

    def draw_specimen_marker(self,obj,link=None):
        key=None if obj is None else (serialize_message(obj),link)
        if key==self.specimen_marker_key:return
        self.specimen_marker_key=key
        if obj is None:
            self.server.erase(MARKER);self.server.applyChanges();return
        im=InteractiveMarker();im.name=MARKER;im.description=''
        im.header.frame_id=obj.header.frame_id or link or 'world'
        im.pose=copy.deepcopy(obj.pose)
        if not any((im.pose.orientation.x,im.pose.orientation.y,im.pose.orientation.z,im.pose.orientation.w)):im.pose.orientation.w=1.
        im.scale=.06
        control=InteractiveMarkerControl();control.always_visible=True;control.interaction_mode=InteractiveMarkerControl.MENU
        for shape,pose in zip(obj.primitives,obj.primitive_poses):
            if shape.type!=shape.BOX or len(shape.dimensions)!=3:continue
            marker=Marker();marker.type=Marker.CUBE;marker.pose=copy.deepcopy(pose)
            marker.scale.x,marker.scale.y,marker.scale.z=[v+.002 for v in shape.dimensions]
            marker.color.r=.7;marker.color.g=.2;marker.color.b=.8;marker.color.a=.06
            control.markers.append(marker)
        if not control.markers:return
        im.controls=[control];self.server.insert(im)
        self.specimen_menu.apply(self.server,MARKER);self.server.applyChanges()

    def reset_specimen_service(self,request,response):
        """Same explicit reset as the context menu, acknowledged after removal."""
        try:
            with self.lock:
                if (self.busy or self.moving or self.goal is not None
                        or getattr(self,'model_change',None) or getattr(self,'recovery_attempt_id',None)
                        or getattr(self,'route_cleanup_token',None)):
                    raise RuntimeError('Stop active work before resetting specimen')
                self.busy=True
                self.stop_event.clear()
            try:self.reset_specimen()
            finally:
                with self.lock:self.busy=False
            self.publish()
            response.success=True;response.message='Specimen removed; D555 tracking retained; no motor commands'
        except Exception as exc:
            response.success=False;response.message=str(exc)
        return response

    def attachment_key(self,obj,link):
        # Bind the empty-hand Run action to this worker, acquisition and geometry.
        # The monitored scene and GetPlanningScene can stamp the same body differently.
        body=copy.deepcopy(obj)
        body.header.stamp.sec=body.header.stamp.nanosec=0
        digest=hashlib.sha256(f'{self.tracking_epoch}:{self.specimen_generation}:'.encode())
        digest.update(serialize_message(body))
        return link+':'+digest.hexdigest()

    def specimen_tracking(self):
        link=getattr(self,'specimen_link',None)
        if link is None and self.attached_visual is not None:
            link=self.attached_visual[0]
        enabled=(self.a.output/'tracking.enabled').is_file()
        state=('held' if link else 'busy' if self.busy else
               'searching' if enabled else 'disabled')
        result=dict(state=state,link=link,epoch=self.tracking_epoch,enabled=enabled)
        cache=getattr(self,'specimen_cache',None)
        if (link in ('left_tcp','right_tcp') and cache is not None and not self.busy
                and not self.recovery_required and not self.point_release_pending):
            body,arm_link=cache.specimen()
            if body is not None and arm_link==link and cache.payload_ids=={SPECIMEN}:
                result['attachment']=self.attachment_key(body,link)
        if state!='searching':
            return result
        report=read_json(self.a.output/'tracking-surfaces.json')
        if not isinstance(report,dict) or report.get('specimen_epoch')!=self.tracking_epoch:
            return result
        stamp=report.get('timestamp')
        if (report.get('frame')!='world' or type(stamp) not in (float,int)
                or not 0<=time.time()-stamp<3 or not isinstance(report.get('surfaces'),dict)):
            return result
        targets={}
        for name in NAMES:
            surface=report['surfaces'].get(name)
            if not isinstance(surface,dict) or surface.get('searchable') is not True:
                continue
            center=surface.get('target_center_m')
            if (type(surface.get('points')) is int and surface['points']>0 and
                    isinstance(center,list) and len(center)==3 and
                    all(type(x) in (int,float) and -10<x<10 for x in center)):
                targets[name]=center
        result.update(observed_at=stamp,frame='world',targets=targets)
        return result

    def prepare_pick(self,request,response):
        """Only called at a fresh acquisition boundary, never during transport."""
        return self.complete_specimen(request,response,preparing=True)

    def prepare_empty_pick(self,request,response):
        """One explicit empty-hand Run. Does not command the gripper."""
        params=request.parameters
        if (len(params)!=1 or params[0].name!='empty_pick'
                or params[0].value.type!=ParameterType.PARAMETER_STRING
                or not params[0].value.string_value):
            response.result.reason='Missing empty-hand attachment reference'
            return response
        reply=self.complete_specimen(None,Trigger.Response(),preparing=True,
                                     empty_pick=params[0].value.string_value)
        response.result.successful=reply.success
        response.result.reason=reply.message
        return response

    def complete_specimen(self,request,response,*,preparing=False,empty_pick=None):
        """Called once after the whole BT succeeds, not after individual transfers."""
        timing=CleanupTiming(self);outcome='error'
        try:
            with timing.phase('claim'), self.lock:
                if (self.busy or self.moving or self.goal is not None or self.recovery_required
                        or self.point_release_pending or getattr(self,'model_change',None)
                        or getattr(self,'recovery_attempt_id',None) or getattr(self,'route_cleanup_token',None)
                        or (preparing and getattr(self,'route_lease_token',None))):
                    raise RuntimeError('Specimen cleanup waits for completed, idle work')
                self.busy=True
                # Scoped to this claimed command; direct/manual resets keep
                # their existing API and a rejected concurrent call cannot
                # replace the active command's timing record.
                self._specimen_cleanup_timing=timing
            try:
                if preparing:
                    removed=self.reset_specimen(released_only=True,preparing=True,empty_pick=empty_pick)
                else:
                    removed=self.reset_specimen(released_only=True)
            finally:
                with self.lock:
                    del self._specimen_cleanup_timing
                    self.busy=False
            with timing.phase('publish'):self.publish()
            response.success=True
            response.message='Task specimen cleared; D555 tracking retained' if removed else 'Held specimen retained'
            outcome='cleared' if removed else 'retained'
        except Exception as exc:
            response.success=False;response.message=str(exc)
        finally:
            timing.report(outcome)
        return response

    def reset_specimen(self,*,released_only=False,preparing=False,empty_pick=None):
        with cleanup_phase(self,'state_check'):
            # After the final HOME the BT can finish one feedback cycle before
            # the owner publishes tracking=False. Never replay or reset mid-motion.
            completing = released_only and not preparing
            deadline = time.monotonic() + .5
            state,_=self.state()
            while any(state.get('tracking',{}).values()):
                if not completing or time.monotonic() >= deadline:
                    raise RuntimeError('Stop active motion before resetting specimen')
                time.sleep(.02)
                state,_=self.state()
        # Cleanup needs IDs, not every printer/table triangle. Keep attachment
        # ownership authoritative while avoiding the full environment payload.
        request=GetPlanningScene.Request()
        request.components.components=(PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS |
                                       PlanningSceneComponents.WORLD_OBJECT_NAMES)
        def read_scene():
            # Request current poses, ACM and attachments every time. Only
            # identical immutable mesh buffers are interned by the reader.
            planner = getattr(self, 'pick_planner', None)
            if planner is not None and planner.status().get('ready') and not planner.lock.locked():
                try:
                    return planner.scene()
                except (OSError, RuntimeError, ValueError, KeyError):
                    pass
            return self.pick_service(self.pick_scene,request).scene
        with cleanup_phase(self,'scene_read'):
            scene=read_scene()
        obj,link=find_specimen(scene)
        if preparing:
            loads=payload_attachments(scene.robot_state)
            if len(loads)>1 or (loads and (not link or loads[0].object.id!=SPECIMEN)):
                raise RuntimeError('Another payload is attached; new pick not started')
        if empty_pick is not None:
            if (not preparing or link not in ('left_tcp','right_tcp') or len(loads)!=1
                    or self.attachment_key(obj,link)!=empty_pick):
                raise RuntimeError('Task attachment changed; no reset or motion')
            state,_=self.state()
            if (not state.get('enabled') or state.get('fault') or state.get('feedback_errors')
                    or any(state.get('tracking',{}).values()) or state.get('recovery',{}).get('busy')
                    or state.get('teaching_rearm') or state.get('hold_requested')
                    or any(v.get('phase') not in ('IDLE','HOLD') for v in state.get('teaching',{}).values())
                    or (state.get('gravity_compensation') and not state.get('gravity_ready'))
                    or link[:-4] in state.get('released_sides',[])):
                raise RuntimeError('Robot is not idle for empty-hand start')
        elif link and released_only:
            # Placement detaches in MoveIt. Joint position does not establish release.
            # After an interrupted task the operator can reconcile a stale attachment.
            self.specimen_link=link
            if preparing:
                raise RuntimeError(
                    f'{link}: specimen still attached. Finish placement, or if the gripper is empty, '
                    'select "Clear task specimen (no robot motion)" in RViz and retry.')
            return False
        self.specimen_generation+=1
        if link:
            # Detach first: MoveIt can put it back into the world. Delete second.
            detached=AttachedCollisionObject();detached.link_name=link
            detached.object.id=SPECIMEN;detached.object.operation=CollisionObject.REMOVE
            diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
            diff.robot_state.attached_collision_objects=[detached]
            with cleanup_phase(self,'detach'):
                if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:
                    raise RuntimeError('Specimen detach rejected')
        if link or any(o.id==SPECIMEN for o in scene.world.collision_objects):
            diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True
            diff.world.collision_objects=[CollisionObject(id=SPECIMEN,operation=CollisionObject.REMOVE)]
            with cleanup_phase(self,'world_remove'):
                if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:
                    raise RuntimeError('Specimen world removal rejected')
            with cleanup_phase(self,'scene_verify'):
                scene=read_scene()
        with cleanup_phase(self,'scene_verify'):
            if find_specimen(scene)[0] is not None:raise RuntimeError('Specimen remains in planning scene')
        with cleanup_phase(self,'visual_cleanup'):
            # Explicit cleanup resolves an interrupted release too; otherwise the
            # recovery button would keep rejecting an already empty scene forever.
            (self.a.output/'placement-release-pending.json').unlink(missing_ok=True)
            self.point_release_pending=False
            self.clear_candidates();self.capture_frames=[];self.fused=None
            remaining=[(p,c) for p,c,target in zip(self.scene_points,self.scene_colors,self.scene_target) if not target]
            self.scene_points=[p for p,c in remaining];self.scene_colors=[c for p,c in remaining];self.scene_target=[False]*len(remaining)
            self.pick_object=None
            self.specimen_world=None;self.specimen_model=None;self.inference_reference=None
            self.reports=[];self.preview_paths=[];self.mtc_run_id=None
            getattr(self,'prepared_continuations',{}).clear()
            self.scene_has_payload=bool(payload_attachments(scene.robot_state))
            self.specimen_link=None
            self.tracking_epoch=str(time.time_ns())
            self.cloud_source=None;self._pending_legacy_cloud=False
            self.attached_visual=None
            (self.a.output/'visualization-cloud.npz').unlink(missing_ok=True)
            self.server.erase(MARKER);self.server.applyChanges();self.specimen_marker_key=None
            if hasattr(self,'specimen_cache'):
                with self.specimen_cache_lock:
                    self.specimen_cache=SpecimenSceneCache();self.specimen_cache.apply(compact_scene(scene))
                    self.specimen_visual_key=None
            self.phase='SPECIMEN_RESET';self.detail='Specimen removed; no motor commands'
        return True
