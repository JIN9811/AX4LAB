"""Scale placement on the existing MoveIt owner; no motor/torque interface."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import copy,json,math,time
from grasp_display_capture import save_display
import numpy as np
from scipy.spatial.transform import Rotation
from std_msgs.msg import String
from rclpy.qos import QoSProfile,DurabilityPolicy
import moveit_motion
from moveit_msgs.srv import GetPlanningScene,ApplyPlanningScene
from moveit_msgs.msg import PlanningScene,PlanningSceneComponents,AttachedCollisionObject,CollisionObject
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.scale_place import place_targets,release_geometry
from scan_motion import pose,request,move_goal
from grasp_pick import arm, copy_robot_state
from specimen_observation import verify

def matrix(p):
    t=np.eye(4);q=[p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w]
    if np.linalg.norm(q)>0:t[:3,:3]=Rotation.from_quat(q).as_matrix()
    t[:3,3]=[p.position.x,p.position.y,p.position.z];return t

class PlaceMixin:
    def init_place(self,group):
        self.scale_status=None
        self.create_subscription(String,'/scale/status',self.on_place_scale,QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL),callback_group=group)
    def on_place_scale(self,msg):
        try:self.scale_status=json.loads(msg.data)
        except (ValueError,TypeError):pass
    def placement_pan(self):
        d=self.scale_status
        if not d or d.get('source') not in ('rgbd_geometry_estimate','fused_cloud_model_registration') or not d.get('detection_request_id'):raise RuntimeError('Localized scale pose required')
        p=np.array(d['pan_surface_estimated'],float)
        if p.shape!=(3,) or not np.isfinite(p).all():raise RuntimeError('Invalid pan position')
        return p
    def place_attachment(self,target):
        obj=copy.deepcopy(self.pick_object);t=matrix(obj.pose)@matrix(obj.primitive_poses[0])
        obj.header.frame_id=arm(self)+'_tcp';obj.pose=pose(np.eye(4));obj.primitive_poses=[pose(np.linalg.inv(target)@t)]
        a=AttachedCollisionObject(link_name=arm(self)+'_tcp',object=obj)
        a.touch_links=contact_names([arm(self)])
        return a
    def place_motion_plan(self,target,start,attachment=None,scene_override=None):
        req=request(target,arm(self));req.start_state=copy_robot_state(start);req.start_state.is_diff=False
        goal=move_goal(req,plan_only=True)
        if attachment is not None:
            # Local planning scene only. Attaching removes the source world object;
            # don't send a second REMOVE for the same ID in the same diff.
            replace_payload(goal.request.start_state,[attachment])
            scene=PlanningScene(is_diff=True);scene.robot_state=copy_robot_state(goal.request.start_state);scene.robot_state.is_diff=True
            goal.planning_options.planning_scene_diff=scene
        if scene_override is not None:goal.planning_options.planning_scene_diff=scene_override
        return moveit_motion.plan_trajectory(self,goal)
    def prepare_place(self,plan,target_state):
        from grasp_pick import PickMixin
        pan=self.placement_pan();points=PickMixin.pick_object_points(self)
        attach=self.place_attachment(plan['target'])
        start=copy_robot_state(target_state);replace_payload(start,[attach])
        lift=self.place_motion_plan(plan['lift'],start,attach)
        start=self.pick_end_state(start,lift)
        for yaw in (-math.pi/2,0.,math.pi/2,math.pi):
            self.pick_check()
            final,pre=place_targets(plan['target'],points,pan,yaw)
            try:
                carry=self.place_motion_plan(pre,start,attach)
                at_pre=self.pick_end_state(start,carry)
                descent=self.pick_cartesian(at_pre,final)
                # Verify a retreat exists before allowing the grasp to close.
                at_final=self.pick_end_state(at_pre,descent)
                released=self.released_scene(at_final,final,pan)
                self.place_motion_plan(pre,released.robot_state,scene_override=released)
            except RuntimeError as exc:
                self.log('PLACE_REJECTED',yaw=yaw,reason=str(exc));continue
            plan.update(place_pan=pan,place_yaw=yaw,place_final=final,place_pre=pre)
            self.log('PLACE_PLANNED',yaw=yaw,pan=pan.tolist(),final=final.tolist(),pre=pre.tolist())
            return
        raise RuntimeError('No candidate has a complete carry/descent/retreat route')
    def released_scene(self,start,tcp,pan,*,scene_override=None):
        if scene_override is None:
            # Reuse the native reader for a fresh diff, including the current ACM.
            # Downloading all static meshes here stalled touchdown for seconds.
            if callable(getattr(self, 'route_scene', None)):
                scene_override=self.route_scene()
            else:
                req=GetPlanningScene.Request();req.components.components=1023
                scene_override=self.pick_service(self.pick_scene,req).scene
        # Static printer/workcell meshes do not change when releasing a small
        # specimen. Copy the fields we edit, not every mesh vertex/triangle.
        scene=copy.copy(scene_override)
        scene.world=copy.copy(scene_override.world)
        scene.allowed_collision_matrix=copy.deepcopy(scene_override.allowed_collision_matrix)
        attached=[a for a in start.attached_collision_objects if a.object.id=='grasp_search_specimen']
        if len(attached)!=1:raise RuntimeError('Expected specimen attachment for release preview')
        obj=copy.deepcopy(attached[0].object)
        world=tcp@matrix(obj.pose)@matrix(obj.primitive_poses[0])
        world[2,3]=float(pan[2])+float(np.abs(world[2,:3])@np.array(obj.primitives[0].dimensions))/2
        obj.header.frame_id='world';obj.pose=pose(np.eye(4));obj.primitive_poses=[pose(world)];obj.operation=CollisionObject.ADD
        scene.is_diff=False
        state=copy.copy(start)
        state.attached_collision_objects=[]
        scene.robot_state=self.pick_open_state(state)
        scene.robot_state.is_diff=False
        scene.robot_state.attached_collision_objects=[a for a in start.attached_collision_objects if a.object.id!=obj.id]
        scene.world.collision_objects=[o for o in scene.world.collision_objects if o.id!=obj.id]+[obj]
        return scene
    def place_state(self):
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE|PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        return self.pick_live_start(self.pick_service(self.pick_scene,req).scene.robot_state)
    def run_place(self,plan):
        self.pick_check()
        if not np.allclose(self.placement_pan(),plan['place_pan'],atol=.002):raise RuntimeError('Scale moved since preflight; retaining grasp')
        # Capture actual grasp TCP before lift; relative 83 mm rise comes from the
        # pan geometry, not the observed (biased) bottom of the point cloud.
        from grasp_pick import PickMixin
        points=PickMixin.pick_object_points(self);final,pre=place_targets(self.pick_contact_tcp,points,plan['place_pan'],plan['place_yaw'])
        state=self.place_state()
        if len(payload_attachments(state))!=1 or payload_attachments(state)[0].link_name!=arm(self)+'_tcp':raise RuntimeError('Held specimen attachment missing')
        self.phase='PLACE_CARRY';self.detail='Carrying to scale with attached-object collision checking'
        self.pick_run_trajectory(self.place_motion_plan(pre,state))
        self.phase='PLACE_DESCEND';self.pick_run_trajectory(self.pick_cartesian(self.place_state(),final))
        _,q=self.pick_check();actual=fk(self.model,q)[arm(self)+'_tcp']
        delta=actual[:3,3]-final[:3,3];angle=Rotation.from_matrix(actual[:3,:3]@final[:3,:3].T).magnitude()
        self.log('PLACE_ENDPOINT',xyz_error_m=delta.tolist(),angle_error_rad=angle)
        if np.linalg.norm(delta[:2])>.008 or abs(delta[2])>.004 or angle>.08:raise RuntimeError('Measured placement endpoint not reached; gripper remains closed')
        self.log('PLACE_RELEASE_GEOMETRY',**release_geometry(self.pick_contact_tcp,actual,points,plan['place_pan']))
        released=self.released_scene(self.place_state(),actual,plan['place_pan'])
        retreat=self.place_motion_plan(pre,released.robot_state,scene_override=released)
        self.phase='PLACE_OPEN';self.pick_gripper(True)
        # Detach, then query/update world pose. Never remove the specimen from
        # visualization on successful release.
        state=self.place_state();attached=payload_attachments(state)[0]
        world_object=actual@matrix(attached.object.pose)@matrix(attached.object.primitive_poses[0])
        detach=AttachedCollisionObject(link_name=arm(self)+'_tcp');detach.object.id='grasp_search_specimen';detach.object.operation=CollisionObject.REMOVE
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.robot_state.attached_collision_objects=[detach]
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:raise RuntimeError('Released, but scene detach failed')
        obj=copy.deepcopy(self.pick_object);obj.header.frame_id='world';obj.pose=pose(np.eye(4));obj.primitive_poses=[pose(world_object)]
        # The object settles the 4 mm release clearance onto the pan.
        world_object[2,3]=plan['place_pan'][2]+float(np.abs(world_object[2,:3])@np.array(obj.primitives[0].dimensions))/2
        obj.primitive_poses=[pose(world_object)]
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.world.collision_objects=[obj]
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:raise RuntimeError('Released, but placed scene update failed')
        original=matrix(self.pick_object.pose)@matrix(self.pick_object.primitive_poses[0]);change=world_object@np.linalg.inv(original)
        cloud=np.array(self.scene_points);mask=np.array(self.scene_target,dtype=bool);cloud[mask]=cloud[mask]@change[:3,:3].T+change[:3,3]
        with self.publish_lock:self.scene_points=cloud.tolist();self.attached_visual=None;self.specimen_world=world_object
        save_display(self)
        self.clear_candidates();self.pick_object=obj
        self.phase='PLACE_RETREAT';self.pick_run_trajectory(retreat, for_capture=True)
        expected=world_object.copy();expected[:2,3]=plan['place_pan'][:2]
        verify(self,'place',arm(self),expected,obj.primitives[0].dimensions,tcp_before=actual,
               support_z=plan['place_pan'][2],cad=self.held_cad is not None)
        self.phase='PLACE_DONE';self.detail='Observed specimen on scale pan after retreat'
        self.log('PLACE_DONE',pan=plan['place_pan'].tolist())
