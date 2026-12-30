"""Place the existing MoveIt attachment at the RViz sphere; no direct motor IO."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import copy,math
from contextlib import nullcontext
from itertools import product
from grasp_display_capture import save_display
import numpy as np
from rebot_vr_mock.gripper_width import open_position
from moveit_msgs.msg import PlanningScene,AttachedCollisionObject,CollisionObject,DisplayTrajectory
from moveit_msgs.srv import ApplyPlanningScene,GetStateValidity,GetPlanningScene
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.hardware_observation import positions_to_joints
from rebot_vr_mock.point_place import placement_targets,release_check,validate_point
from rebot_vr_mock.foundation_grasp import model_geometry
from grasp_pick import arm,other_arm
from grasp_place import matrix
from scan_motion import pose
from held_route_bridge import HeldRouteBridge
from rebot_vr_mock.specimen_verification import VerificationStopped
from specimen_observation import verify
from placement_contact import confirm_support, open_torque_reader, slow_touchdown, touch_support


def released_collision_checks(scene):
    acm=scene.allowed_collision_matrix
    if 'grasp_search_specimen' in acm.entry_names:
        i=acm.entry_names.index('grasp_search_specimen')
        for j,name in enumerate(acm.entry_names):
            if name!='grasp_search_specimen':
                acm.entry_values[i].enabled[j]=False;acm.entry_values[j].enabled[i]=False
    return scene


def supported_release_scene(scene):
    scene=released_collision_checks(scene)
    obj=next(o for o in scene.world.collision_objects if o.id=='grasp_search_specimen')
    # MoveIt can report exactly coplanar faces as a collision in the home
    # check. This is numerical separation of the settled scene object only.
    obj.primitive_poses[0].position.z+=.00001
    return scene


def attachment_geometry(state,side):
    attached=payload_attachments(state)
    if len(attached)!=1 or attached[0].object.id!='grasp_search_specimen' or attached[0].link_name!=side+'_tcp':
        raise RuntimeError('One specimen attached to selected arm TCP required')
    a=attached[0];obj=a.object
    if obj.header.frame_id not in ('',a.link_name):raise RuntimeError('Unexpected specimen attachment frame')
    if len(obj.primitives)!=1 or len(obj.primitive_poses)!=1 or obj.primitives[0].type!=obj.primitives[0].BOX:
        raise RuntimeError('Expected one attached specimen box')
    dims=np.array(obj.primitives[0].dimensions);relative=matrix(obj.pose)@matrix(obj.primitive_poses[0])
    model_geometry(relative,np.array([-dims/2,dims/2]),margin_m=0.)
    return a,relative,dims


class HeldPlace(HeldRouteBridge):
    def init_held_place(self,group):
        self.place_validity=self.create_client(GetStateValidity,'/check_state_validity',callback_group=group)
        self.point_release_pending=(self.a.output/'placement-release-pending.json').exists()
        if self.point_release_pending:self.recovery_required=True
        self.init_held_routes(group)

    def point_place_context(self,up_face=None,*,support=None):
        selected_face=up_face
        cad=getattr(self,'held_cad',None)
        if selected_face is not None and cad is None:
            raise RuntimeError('Numbered CAD face requires a freshly attached FoundationPose specimen')
        s,q=self.state(True)
        self.pick_right={k:v for k,v in q.items() if k.startswith(other_arm(self)+'_')}
        if s['raw'][arm(self)][6]<=.15:raise RuntimeError('Gripper appears closed/empty; held placement rejected')
        state=self.place_state();attached,relative,dims=attachment_geometry(state,arm(self))
        if self.specimen_world is None:raise RuntimeError('Captured specimen reference pose unavailable')
        if selected_face is not None:
            saved=cad['attachment'];obj=saved.object
            saved_relative=matrix(obj.pose)@matrix(obj.primitive_poses[0])
            if (saved.link_name!=attached.link_name or obj.id!=attached.object.id or
                    not np.allclose(saved_relative,relative,atol=1e-8,rtol=0) or
                    not np.allclose(obj.primitives[0].dimensions,dims,atol=1e-8,rtol=0) or
                    not np.allclose(cad['reference'],matrix(pose(self.specimen_world)),atol=1e-8,rtol=0)):
                raise RuntimeError('Attached specimen no longer matches the FoundationPose CAD reference')
        names,values=positions_to_joints(arm(self),[0.]*6+[open_position(arm(self))])
        self.pick_open_fingers={n:v for n,v in zip(names,values) if '_gripper_joint' in n}
        context=dict(start=state,attachment=copy.deepcopy(attached),relative=relative,dimensions=dims,
                     reference=np.array(self.specimen_world),point=validate_point(self.place_point),up_face=selected_face)
        if support=='utm_platen':
            region,revision=self.read_search_surface(support)
            context.update(point=np.array([region.x,region.y,region.z]),support=region,revision=revision,
                           support_radius=region.size/2)
            self.check_placement_support(context)
        elif selected_face is None:
            # Only the marker's XY is needed for the fixed tabletop.
            context['point'][2]=0.
        return context

    def check_placement_support(self,context,*,geometry=True):
        expected=context.get('support')
        if expected is None:
            return
        from grasp_support_scene import validate_support_scene
        current,revision=self.read_search_surface(expected.surface)
        if revision!=context['revision'] or not np.allclose(
                [current.x,current.y,current.z,current.ceiling],
                [expected.x,expected.y,expected.z,expected.ceiling],atol=.001,rtol=0):
            raise RuntimeError('UTM support or clearance changed during placement')
        if geometry:
            validate_support_scene(self.route_scene(),current)

    def check_point_opening(self,state):
        # Check intermediate finger geometry against the live world while the
        # specimen is still attached. Existing touch links allow finger contact.
        for ratio in np.linspace(0.,1.,11):
            self.pick_check();opening=copy.deepcopy(state)
            for i,name in enumerate(opening.joint_state.name):
                if name in self.pick_open_fingers:
                    old=opening.joint_state.position[i]
                    opening.joint_state.position[i]=old+float(ratio)*(self.pick_open_fingers[name]-old)
            result=self.pick_service(self.place_validity,GetStateValidity.Request(robot_state=opening,group_name=arm(self)+'_arm'))
            if not result.valid:raise RuntimeError('Gripper opening would collide at placement')

    def plan_held_placement(self,context):
        self.phase='PLACE_PLAN';self.detail='Planning level placement and retreat'
        yaws=(0.,-math.pi/2,math.pi/2,math.pi)
        if context.get('support'):
            # For the platen, try aligning the supported face to the machine's
            # axes first, while keeping the originally chosen bottom face.
            reference=context['reference']
            heading=math.atan2(reference[1,0],reference[0,0])
            yaws=tuple(axis-heading for axis in (math.pi,0.,math.pi/2,-math.pi/2))+yaws
        for yaw,height in product(yaws,(.055,.030,.014)):
            self.pick_check()
            stage='geometry'
            try:
                plan=placement_targets(context['relative'],context['reference'],context['dimensions'],context['point'],yaw,
                                       up_face=context.get('up_face'),support_radius=context.get('support_radius'),pre_height=height)
                if context.get('support') and plan['object_final'][2,3]-context['point'][2]+context['dimensions'].max()/2+height>=context['support'].ceiling:
                    raise ValueError('UTM opening is too small for the carry pose')
                stage='carry';carry=self.place_motion_plan(plan['pre'],context['start'])
                at_pre=self.pick_end_state(context['start'],carry)
                stage='descent';descent=self.pick_cartesian(at_pre,plan['hover'])
                at_hover=self.pick_end_state(at_pre,descent)
                stage='touchdown';touchdown=slow_touchdown(self.pick_cartesian(at_hover,plan['final']))
                at_final=self.pick_end_state(at_hover,touchdown)
                stage='held retreat';self.pick_cartesian(at_final,plan['pre'])
                stage='opening';self.check_point_opening(at_final)
                released=supported_release_scene(self.released_scene(at_final,plan['final'],context['point']))
                stage='retreat';retreat=self.point_retreat(released,plan['pre'])
                plan.update(carry=carry,descent=descent,touchdown=touchdown,retreat=retreat)
                self.log('POINT_PLACE_PLANNED',point=context['point'].tolist(),yaw=yaw,
                         face_axis=plan['face_axis'],face_sign=plan['face_sign'],tcp=plan['final'].tolist())
                return plan
            except (RuntimeError,ValueError) as exc:self.log('POINT_PLACE_REJECTED',yaw=yaw,stage=stage,reason=str(exc))
        raise RuntimeError('No complete collision-checked level placement/open/retreat route')

    def point_retreat(self,released,target,**cartesian):
        # Cartesian queries honor their explicit future start; the physical OMPL
        # request adapter intentionally replaces arm starts with current HOLD.
        # Represent the released obstacle as a world-fixed body ONLY inside the
        # query RobotState. It has a fresh ID, so old grasp ACM exemptions cannot
        # hide collisions. Nothing is applied/published to the live scene here.
        # replace_payload installs a fresh list. Keep the static tool meshes
        # shared and read-only rather than walking every vertex in Python.
        state=copy.copy(released.robot_state);state.is_diff=False
        obj=copy.deepcopy(next(o for o in released.world.collision_objects if o.id=='grasp_search_specimen'))
        obj.id='point_place_released_obstacle';obj.header.frame_id='world'
        replace_payload(state,[AttachedCollisionObject(link_name='world',object=obj,touch_links=['world'])])
        return self.pick_cartesian(state,target,**cartesian)

    def release_point_scene(self,released,context):
        obj=next(o for o in released.world.collision_objects if o.id=='grasp_search_specimen')
        detach=AttachedCollisionObject(link_name=arm(self)+'_tcp')
        detach.object.id=obj.id;detach.object.operation=CollisionObject.REMOVE
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.robot_state.attached_collision_objects=[detach]
        # MoveIt applies attached-state changes before world objects in a diff.
        # One acknowledged transaction avoids an intermediate missing specimen
        # and a full workcell mesh download while the arm holds the scale pose.
        diff.world.collision_objects=[obj]
        diff.allowed_collision_matrix=released.allowed_collision_matrix
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:
            raise RuntimeError('Released, but placed scene update failed')
        self.scene_has_payload = False
        world=matrix(obj.pose)@matrix(obj.primitive_poses[0]);change=world@np.linalg.inv(context['reference'])
        cloud=np.asarray(self.scene_points,float).reshape(-1,3);mask=np.asarray(self.scene_target,bool)
        cloud[mask]=cloud[mask]@change[:3,:3].T+change[:3,3]
        with self.publish_lock:
            self.scene_points=cloud.tolist();self.attached_visual=None;self.specimen_world=world
        save_display(self)
        self.pick_object=obj;self.clear_candidates()
        self.held_cad=None
        if hasattr(self,'save_held_cad'):self.save_held_cad()

    def execute_held_placement(self,context,plan):
        self.check_placement_support(context)
        geometry_only=(self.a.output/'placement-geometry-only').exists()
        self.log('PLACEMENT_RELEASE_MODE',geometry_only=geometry_only)
        with (nullcontext() if geometry_only else open_torque_reader(self)) as reader:
            if reader is not None:
                reader.wait_ready(self.pick_check)
            self.phase='PLACE_CARRY';self.detail='Carrying held specimen above placement point'
            self.pick_run_trajectory(plan['carry'])
            self.check_placement_support(context)
            self.phase='PLACE_DESCEND'
            self.pick_run_trajectory(plan['descent'])
            self.phase='PLACE_TOUCHDOWN'
            self.detail=('Moving to the planned 0.5 mm release clearance' if geometry_only
                         else 'Checking support load before opening the gripper')
            try:
                if geometry_only:
                    def check_descent():
                        self.pick_check()
                        self.check_placement_support(context,geometry=False)
                    self.pick_run_trajectory(plan['touchdown'],check=check_descent)
                else:
                    contact=touch_support(self,plan['touchdown'],context['relative'],reader,
                                          lambda:self.check_placement_support(context,geometry=False))
                _,q=self.pick_check();actual=fk(self.model,q)[arm(self)+'_tcp']
                info=release_check(actual,context['relative'],context['dimensions'],context['point'],
                                   plan['face_axis'],plan['face_sign'],contact=True,support_radius=context.get('support_radius'))
                self.log('POINT_PLACE_ENDPOINT',**info)
                state=self.place_state();self.check_point_opening(state)
                released=supported_release_scene(self.released_scene(state,actual,context['point']))
                retreat=self.point_retreat(released,plan['pre'])
                self.check_placement_support(context)
                if reader is not None:
                    confirm_support(self,reader,contact)
            except (RuntimeError,ValueError):
                if not self.stop_event.is_set() and not self.moving:
                    # Plan the recovery from retained targets if the touchdown
                    # hadn't started or a completed stage stopped elsewhere.
                    self.pick_run_trajectory(self.pick_cartesian(self.place_state(),plan['pre']))
                raise
        self.phase='PLACE_OPEN';self.point_release_pending=True
        import json
        pending=self.a.output/'placement-release-pending.json'
        pending.write_text(json.dumps({'point':context['point'].tolist(),'side':arm(self),'message':'Release/scene reconciliation required if interrupted'}))
        self.pick_gripper(True)
        cad=self.held_cad is not None
        self.release_point_scene(released,context)
        self.point_release_pending=False;pending.unlink(missing_ok=True)
        platen = getattr(context.get('support'), 'surface', None) == 'utm_platen'
        if platen:
            # Same endpoint + measured jaw feedback as the MTC transfer. The
            # retreat wrist sees the upper crosshead, not the lower platen.
            from utm_setdown import remember, setdown
            hint = setdown(dict(utm=plan, dimensions=context['dimensions']), actual, context['support'])
            remember(self, hint)
            self.log('UTM_RELEASE_FEEDBACK', side=arm(self), source='tcp_and_measured_opening',
                     center_m=np.asarray(hint['box_world'])[:3,3].tolist())
        self.phase='PLACE_RETREAT';self.pick_run_trajectory(retreat, for_capture=not platen)
        if not platen:
            verify(self,'place',arm(self),plan['object_settled'],context['dimensions'],tcp_before=actual,
                   support_z=context['point'][2],cad=cad,level=True)

    def place_held_point(self,plan_only=False,use_selected_face=False,*,support=None):
        if self.point_release_pending:raise RuntimeError('Previous release needs scene reconciliation before placement')
        if use_selected_face:
            if getattr(self,'place_face',None) is None:raise RuntimeError('Choose an UP face number before numbered placement')
            return self.place_held_route(plan_only=plan_only)
        # Ordinary Place remains the existing single-arm level placement.
        context=self.point_place_context(support=support) if support else self.point_place_context()
        if plan_only:
            plan=self.plan_held_placement(context)
            self.paths.publish(DisplayTrajectory(model_id='dual_rebot_rs',trajectory_start=context['start'],
                trajectory=[plan['carry'],plan['descent'],plan['touchdown'],plan['retreat']]))
            self.phase='PLACE_PLANNED';self.detail='Level placement planned; no motion or gripper command'
            return
        try:
            plan=self.plan_held_placement(context)
            self.execute_held_placement(context,plan)
        except VerificationStopped:
            raise
        except Exception as exc:
            if self.point_release_pending:
                self.recovery_required=True
                raise RuntimeError(f'{exc}; release state needs scene reconciliation; no automatic home') from exc
            try:self.return_scan_home()
            except Exception as home_error:
                self.log('POINT_PLACE_HOME_FAILED',error=str(exc),home_error=str(home_error))
                raise RuntimeError(f'{exc}; home return failed/skipped: {home_error}') from exc
            self.log('POINT_PLACE_FAILED_HOME_RETURNED',error=str(exc));raise
        self.return_scan_home()
        self.phase='PLACE_DONE';self.detail='Released at placement point, retreated and returned home'
        self.log('POINT_PLACE_DONE',point=context['point'].tolist())
