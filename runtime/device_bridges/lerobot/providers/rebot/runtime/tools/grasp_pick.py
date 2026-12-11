"""One-view pick on the existing MoveIt executor and motor owner; no CAN writer."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import copy,json,math,time
from grasp_display_capture import save_display
import numpy as np
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.gripper_coordinates import model_finger_position
from types import SimpleNamespace
from rclpy.action import ActionClient
from rclpy.serialization import serialize_message, deserialize_message
from std_srvs.srv import SetBool
from std_msgs.msg import String
from sensor_msgs.msg import JointState
from control_msgs.action import FollowJointTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from moveit_msgs.action import ExecuteTrajectory
import moveit_motion
from moveit_msgs.srv import GetCartesianPath,ApplyPlanningScene,GetPlanningScene,GetPositionIK
from moveit_msgs.msg import CollisionObject,AttachedCollisionObject,PlanningScene,PlanningSceneComponents,AllowedCollisionEntry,RobotState,ObjectColor
from shape_msgs.msg import SolidPrimitive
from rebot_vr_mock.single_pick import run_single_pick, ClosureEvidence
from rebot_vr_mock.specimen_verification import VerificationStopped
from specimen_observation import verify
from rebot_vr_mock.grasp_search import observation_candidates
from rebot_vr_mock.specimen_collision import fit_specimen_box

def arm(node):
    return getattr(node,'side','left')

def other_arm(node):
    return 'right' if arm(node)=='left' else 'left'

def read_robot_state(node):
    """Read joints and attachments without transferring the world collision mesh."""
    request = GetPlanningScene.Request()
    request.components.components = (PlanningSceneComponents.ROBOT_STATE |
                                     PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS)
    return node.pick_service(node.pick_scene, request).scene.robot_state

def copy_robot_state(state):
    """Isolate every state field using ROS serialization, not Python vertex walks."""
    return deserialize_message(serialize_message(state), RobotState)

class PickMixin:
    def init_pick(self,group):
        self.specimen_model=None
        self.pick_cad_object=None;self.held_cad=None
        self.pick_cart=self.create_client(GetCartesianPath,'/compute_cartesian_path',callback_group=group)
        self.pick_ik=self.create_client(GetPositionIK,'/compute_ik',callback_group=group)
        self.pick_apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene',callback_group=group)
        self.pick_scene=self.create_client(GetPlanningScene,'/get_planning_scene',callback_group=group)
        self.pick_execute=ActionClient(self,ExecuteTrajectory,'/execute_trajectory',callback_group=group)
        self.pick_fingers={side:self.create_client(SetBool,'/hardware/planning_gripper/'+side,callback_group=group) for side in ('left','right')}
        self.pick_gripper_models={side:ActionClient(self,FollowJointTrajectory,'/'+side+'_gripper_controller/follow_joint_trajectory',callback_group=group) for side in ('left','right')}
        self.pick_finger=self.pick_fingers[arm(self)]
        self.pick_gripper_model=self.pick_gripper_models[arm(self)]
        self.pick_held=None
        self.create_subscription(JointState,'/hardware/accepted_targets',self.on_pick_held,10,callback_group=group)
        self.pick_contact=0.
        self.create_subscription(String,'/hardware/gripper_contact',self.on_pick_contact,10,callback_group=group)
    def on_pick_held(self,msg):
        age=self.get_clock().now().nanoseconds/1e9-(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9)
        if 0<=age<=.25 and len(msg.name)==len(msg.position) and len(set(msg.name))==len(msg.name):
            self.pick_held=(time.monotonic()-age,dict(zip(msg.name,msg.position)))
    def on_pick_contact(self,msg):
        try:
            data=json.loads(msg.data)
            if data.get('side')==arm(self) and data.get('type')=='gripper_contact':
                stamp=float(data['stamp'])
                if 0<=time.monotonic()-stamp<=.2:self.pick_contact=stamp
        except (ValueError,TypeError,KeyError):pass
    def pick_service(self,client,request):
        if not client.wait_for_service(timeout_sec=2.):raise RuntimeError('Pick service unavailable: '+client.srv_name)
        started=time.monotonic();future=client.call_async(request)
        try:
            return self.await_future(future,15)
        except Exception as exc:
            self.log('ROS_SERVICE_FAILED',service=client.srv_name,seconds=time.monotonic()-started,reason=str(exc))
            raise RuntimeError(f'{client.srv_name}: {exc}') from exc
        finally:
            if not future.done():
                client.remove_pending_request(future);future.cancel()
    def pick_check(self):
        if self.stop_event.is_set():raise RuntimeError('Canceled')
        s,q=self.state()
        if s.get('fault') or s.get('hold_requested') or not s.get('enabled') or not s.get('gravity_ready'):raise RuntimeError('Pick motor owner not ready')
        if any(abs(q[k]-v)>.02 for k,v in self.pick_right.items()):raise RuntimeError('Other arm moved during pick')
        return s,q
    def pick_object_points(self):
        if getattr(getattr(self,'a',None),'grasp_backend',None)=='yolo_foundationpose':
            if getattr(self,'specimen_model',None) is None:raise RuntimeError('Fresh accepted FoundationPose geometry required')
            return np.array(self.specimen_model['corners_world'])
        xyz,_,mask=self.fused
        return xyz[mask]

    def pick_world_object(self, *, apply=True, measured_fingers_only=False, specimen_geometry=None, cad_geometry=None):
        from grasp_search import pose
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ALLOWED_COLLISION_MATRIX|PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        old=self.pick_service(self.pick_scene,req).scene
        if payload_attachments(old.robot_state):raise RuntimeError('An object is already attached; resolve it before another pick')
        if cad_geometry is None and not measured_fingers_only and getattr(getattr(self,'a',None),'grasp_backend',None)=='yolo_foundationpose':
            cad_geometry = getattr(self, 'specimen_model', None)
            if cad_geometry is None:raise RuntimeError('Fresh accepted FoundationPose geometry required')
        if cad_geometry is not None:
            t=np.array(cad_geometry['box_world']);dimensions=np.array(cad_geometry['dimensions_m'])
        else:
            if measured_fingers_only:
                xyz,_,mask=self.fused
                points=xyz[mask]
            else:
                points=PickMixin.pick_object_points(self)
            if len(points)<45:raise RuntimeError('Not enough target points for collision object')
            t,dimensions=fit_specimen_box(points,remove_sparse=measured_fingers_only)
            if getattr(self, 'run_dir', None) is not None and (self.run_dir/'overhead/metadata.json').is_file():
                # Overhead and raised wrist observations both miss lower sidewalls.
                top = t[2,3] + dimensions[2]/2
                dimensions[2] = top - self.region.z
                t[2,3] = self.region.z + dimensions[2]/2
        if specimen_geometry is not None:
            t,dimensions=specimen_geometry(t,dimensions,self.region.z)
        obj=CollisionObject();obj.id='grasp_search_specimen';obj.header.frame_id='world'
        obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=dimensions.tolist())]
        obj.primitive_poses=[pose(t)];obj.operation=CollisionObject.ADD
        self.specimen_world=t
        self.log('SPECIMEN_COLLISION',dimensions_m=dimensions.tolist(),world_box=t.tolist(),margin_m=getattr(self,'specimen_model',{}).get('margin_m',.001) if getattr(self,'specimen_model',None) else .001)
        self.pick_object=obj
        save_display(self)
        acm=old.allowed_collision_matrix
        names=['grasp_search_specimen']+contact_names(('left','right'))
        permitted=contact_names((arm(self),),fingers_only=measured_fingers_only)
        for name in names:
            if name not in acm.entry_names:
                acm.entry_names.append(name)
                for row in acm.entry_values:row.enabled.append(False)
                acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
        i=acm.entry_names.index(names[0])
        for name in names[1:]:
            j=acm.entry_names.index(name);allowed=name in permitted
            acm.entry_values[i].enabled[j]=allowed;acm.entry_values[j].enabled[i]=allowed
        scene=PlanningScene(is_diff=True);scene.world.collision_objects=[obj];scene.allowed_collision_matrix=acm
        color=ObjectColor(id=obj.id);color.color.r=.7;color.color.g=.2;color.color.b=.8;color.color.a=.06;scene.object_colors=[color]
        if not apply:
            return scene
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=scene)).success:raise RuntimeError('Cannot apply specimen collision object')
        # Bind the CAD axes to this installed object, not the latest inference.
        self.pick_cad_object=copy.deepcopy(obj) if cad_geometry is not None else None
    def pick_candidate_reachable(self,target,pre,joints=None):
        """Cheap exact IK screen before expensive OMPL trials of YOLO poses."""
        from scan_motion import pose
        if joints is None:_,q=self.pick_check()
        else:q=joints  # Explicit snapshot for the read-only RViz preview.
        state=RobotState();state.joint_state.name=list(q);state.joint_state.position=list(q.values())
        # Printer screening passes the same contact as both endpoints. A
        # successful collision-aware solve already answers that exact query.
        goals = (target,) if joints is not None and np.array_equal(target,pre) else (target,pre)
        for goal in goals:
            if joints is None:self.pick_check()
            req=GetPositionIK.Request();ik=req.ik_request
            ik.group_name=arm(self)+'_arm';ik.ik_link_name=arm(self)+'_tcp'
            ik.robot_state=state;ik.pose_stamped.header.frame_id='world';ik.pose_stamped.pose=pose(goal)
            ik.avoid_collisions=True;ik.timeout.nanosec=200000000
            result=self.pick_service(self.pick_ik,req)
            if result.error_code.val!=1:return False
            state=result.solution
        return True

    def pick_cartesian(self,start,target):
        from grasp_search import pose
        req=GetCartesianPath.Request();req.header.frame_id='world';req.start_state=start
        req.group_name=arm(self)+'_arm';req.link_name=arm(self)+'_tcp';req.waypoints=[pose(target)]
        req.max_step=.005;req.jump_threshold=1.5;req.avoid_collisions=True
        if hasattr(req,'max_velocity_scaling_factor'):req.max_velocity_scaling_factor=.1;req.max_acceleration_scaling_factor=.1
        r=self.pick_service(self.pick_cart,req)
        if r.error_code.val!=1 or r.fraction<.999 or len(r.solution.joint_trajectory.points)<2:raise RuntimeError('Cartesian approach/lift incomplete or colliding')
        # Some MoveIt versions do not time-parametrize the Cartesian service.
        times=[p.time_from_start.sec+p.time_from_start.nanosec/1e9 for p in r.solution.joint_trajectory.points]
        if times[-1]<=0 or any(b<=a for a,b in zip(times,times[1:])):raise RuntimeError('Cartesian trajectory has no valid timing')
        return r.solution
    @staticmethod
    def pick_end_state(start,trajectory):
        state=copy_robot_state(start);j=state.joint_state
        values=dict(zip(j.name,j.position));values.update(zip(trajectory.joint_trajectory.joint_names,trajectory.joint_trajectory.points[-1].positions))
        j.name=list(values);j.position=list(values.values());j.velocity=[];j.effort=[];state.is_diff=False
        return state
    def pick_run_trajectory(self,trajectory,*,check=None,settle=True):
        check=check or self.pick_check
        check()
        moveit_motion.execute_trajectory(self,trajectory,self.pick_right,check=check)
        if settle:
            self.settle(self.pick_right)
        return check()
    def sync_pick_gripper(self):
        # Only the virtual finger geometry is updated; existing owner remains the
        # sole CAN writer and its planning gripper target remains unchanged.
        _,q=self.pick_check()
        side=arm(self)
        names=[side+'_gripper_joint1',side+'_gripper_joint2']
        if not self.pick_gripper_model.wait_for_server(timeout_sec=2.):raise RuntimeError('Gripper collision model controller unavailable')
        goal=FollowJointTrajectory.Goal();goal.trajectory.joint_names=names
        # Signed encoder noise remains in measured feedback. Keep the virtual
        # model within its rail limits so a gripper state cannot veto arm output.
        positions=[model_finger_position(side,q[n]) for n in names]
        # The real gripper has already arrived/contacted. Two 100 Hz sampler
        # ticks synchronize its virtual geometry; still await the action ACK.
        goal.trajectory.points=[JointTrajectoryPoint(positions=positions,time_from_start=Duration(nanosec=20000000))]
        handle=self.await_future(self.pick_gripper_model.send_goal_async(goal),3)
        if not handle.accepted:raise RuntimeError('Gripper collision geometry sync rejected')
        result=self.await_future(handle.get_result_async(),4)
        if result.status!=4 or result.result.error_code!=0:raise RuntimeError('Gripper collision geometry sync failed')
    def pick_live_start(self,state):
        _,q=self.pick_check()
        if self.pick_held is None or not 0<=time.monotonic()-self.pick_held[0]<=.25:raise RuntimeError('No fresh retained motor target for Cartesian start')
        held=self.pick_held[1]
        for i,n in enumerate(state.joint_state.name):
            if n.startswith(arm(self)+'_gripper_joint'):state.joint_state.position[i]=q[n]
            elif n.startswith(('left_joint','right_joint')):state.joint_state.position[i]=held[n]
        state.is_diff=False
        return state
    def pick_gripper(self,opening):
        self.pick_check();sent=time.monotonic();sent_wall=time.time();evidence=ClosureEvidence()
        result=self.pick_service(self.pick_finger,SetBool.Request(data=opening))
        if not result.success:raise RuntimeError(result.message)
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            s,q=self.pick_check();raw=s['raw'][arm(self)][6]
            if s['timestamp']<=sent_wall:
                time.sleep(.03);continue
            if opening and raw>=open_position(arm(self))-math.radians(5):
                self.sync_pick_gripper();return True
            if not opening and raw<.10:
                self.stop_unconfirmed_closure('failure','Measured empty closure')
            if not opening and self.pick_contact>sent:
                self.log('PICK_CONTACT_ESTIMATE',raw=raw);self.sync_pick_gripper();return True
            if not opening and s['timestamp']>sent_wall and evidence.update(raw,s['timestamp']):
                self.log('PICK_CONTACT_ESTIMATE',raw=raw,source='stable_nonempty_closing_obstruction')
                self.sync_pick_gripper();return True
            time.sleep(.03)
        if opening:raise RuntimeError('Gripper did not reach open position')
        self.stop_unconfirmed_closure('insufficient','No fresh, stable gripper contact estimate')

    def stop_unconfirmed_closure(self,outcome,reason):
        self.verification=dict(schema='rebot.specimen_verification.v1',run_id=self.run_dir.name,
                               stage='close',side=arm(self),outcome=outcome,reason=reason,action='stop')
        self.log('SPECIMEN_VERIFICATION',**self.verification)
        raise VerificationStopped(reason+'; lift not executed')

    def resume_pick_lift(self):
        from rebot_vr_mock.grasp_geometry import fk
        s,q=self.state(True)
        self.pick_right={k:v for k,v in q.items() if k.startswith(other_arm(self)+'_')}
        if s['raw'][arm(self)][6]<=.15:raise RuntimeError('Gripper is closed/empty; no lift')
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE|PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        state=self.pick_service(self.pick_scene,req).scene.robot_state
        attached=payload_attachments(state)
        if len(attached)!=1 or attached[0].object.id!='grasp_search_specimen' or attached[0].link_name!=arm(self)+'_tcp':
            raise RuntimeError('Expected one specimen attached to selected TCP; no lift')
        before=fk(self.model,q)[arm(self)+'_tcp']
        from grasp_place import matrix
        obj=attached[0].object
        source=before@matrix(obj.pose)@matrix(obj.primitive_poses[0])
        baseline=verify(self,'before_lift',arm(self),source,obj.primitives[0].dimensions,
                        tcp_before=before,cad=self.held_cad is not None)
        source[:3,3]=baseline.center
        state=self.pick_service(self.pick_scene,req).scene.robot_state
        if payload_attachments(state)!=attached:
            raise VerificationStopped('Specimen attachment changed during pre-lift observation')
        target=before.copy();target[2,3]+=.05
        self.phase='PICK_LIFT';self.detail='Resume collision-checked 5cm lift'
        start=self.pick_live_start(state)
        self.pick_run_trajectory(self.pick_cartesian(start,target))
        self.verify_lift(before,source,obj.primitives[0].dimensions)
        self.phase='PICK_DONE';self.detail='Observed lifted specimen; gripper remains holding.'

    def verify_lift(self,before,source,dimensions):
        from rebot_vr_mock.grasp_geometry import fk
        _,q=self.pick_check()
        expected=fk(self.model,q)[arm(self)+'_tcp']@np.linalg.inv(before)@source
        verify(self,'pick',arm(self),expected,dimensions,tcp_before=before,start_z=source[2,3],
               cad=self.held_cad is not None)

    def pick_attach_object(self, *, attachment=None):
        from rebot_vr_mock.grasp_geometry import fk
        if attachment is None:
            req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE
            state=self.pick_live_start(self.pick_service(self.pick_scene,req).scene.robot_state)
            q=dict(zip(state.joint_state.name,state.joint_state.position))
            # Bind to the same retained target used by the next motion plan.
            attachment=self.place_attachment(fk(self.model,q)[arm(self)+'_tcp'])
        attached=attachment
        scene=PlanningScene(is_diff=True);scene.robot_state.is_diff=True
        scene.robot_state.attached_collision_objects=[attached]
        if not self.pick_service(self.pick_apply,ApplyPlanningScene.Request(scene=scene)).success:
            raise RuntimeError('Could not attach held object')
        # Relink the overlay immediately, before sending the lift trajectory.
        self.specimen_generation += 1
        self.scene_has_payload = True
        self.update_attached_visual(attached.object, attached.link_name)
        self.draw_specimen_marker(attached.object, attached.link_name)
        self.publish()
        from grasp_place import matrix
        self.held_cad=None
        if self.pick_object==getattr(self,'pick_cad_object',None):
            self.held_cad=dict(attachment=copy.deepcopy(attached),
                reference=matrix(self.pick_object.pose)@matrix(self.pick_object.primitive_poses[0]))
        if hasattr(self,'save_held_cad'):self.save_held_cad()

    def pick_open_state(self,state):
        state=copy_robot_state(state)
        for i,name in enumerate(state.joint_state.name):
            if name.startswith(arm(self)+'_gripper_joint'):
                state.joint_state.position[i]=self.pick_open_fingers[name]
        return state

    def check_pick_surface_scene(self):
        if self.region.surface in (None, 'table'):
            return
        from grasp_support_scene import validate_support_scene
        req = GetPlanningScene.Request()
        req.components.components = PlanningSceneComponents.WORLD_OBJECT_GEOMETRY
        scene = self.pick_service(self.pick_scene, req).scene
        validate_support_scene(scene, self.region)

    def assert_scan_empty(self):
        req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        self.scene_has_payload = bool(payload_attachments(self.pick_service(self.pick_scene,req).scene.robot_state))
        if self.scene_has_payload:
            raise RuntimeError('A specimen is already attached; complete Place before another scan/pick')

    def single_pick(self,plan_only=False,place=False,scan_only=False):
        try:
            options=dict(plan_only=plan_only,place=place)
            if scan_only:options['scan_only']=True
            self._single_pick(**options)
        except VerificationStopped:
            raise  # Keep the current settled pose until the specimen is reconciled.
        except Exception as exc:
            if plan_only:
                raise
            # A completed failed segment may return home; Stop, live motion,
            # stale feedback and motor faults are rejected by return_scan_home.
            # Keep any attached specimen and the existing gripper HOLD intact.
            try:
                self.return_scan_home()
            except Exception as home_error:
                self.log('PICK_HOME_FAILED',error=str(exc),home_error=str(home_error))
                raise RuntimeError(f'{exc}; home return failed/skipped: {home_error}') from exc
            self.log('PICK_FAILED_HOME_RETURNED',error=str(exc))
            raise
        if not plan_only or scan_only:
            # Home is after the confirmed lift (or completed placement), never
            # between capture and grasp. MoveIt checks the attached object too.
            self.return_scan_home()
            if scan_only:
                self.candidates=[(g,t,pre,self.inference_reference) for g,t,pre,_ in self.candidates]
            self.phase='SCAN_DONE' if scan_only else 'PLACE_DONE' if place else 'PICK_DONE'
            self.detail='Three-view scan completed; returned home. Gripper not operated.' if scan_only else 'Placement completed; returned home.' if place else 'Lift completed; returned home with gripper HOLD retained.'

    def _single_pick(self,plan_only=False,place=False,scan_only=False):
        from grasp_search import pose
        self.placing=place
        _,q=self.state(True);self.pick_right={k:v for k,v in q.items() if k.startswith(other_arm(self)+'_')}
        selected={}
        def observe():
            self.phase='PICK_OBSERVE';self.detail='Planning one observation pose'
            for cam in observation_candidates(self.region,0):
                self.pick_check();target=cam@np.linalg.inv(self.tcp_camera);r=self.preview_one(target)
                if r.error_code.val==1 and r.trajectory.joint_trajectory.points:
                    self.execute(target,self.pick_right);self.settle(self.pick_right);return
            raise RuntimeError('No feasible observation pose for current region')
        def capture():
            self.phase='CAPTURE'
            if getattr(self.a,'grasp_backend','graspnet')=='yolo_foundationpose':self.capture_three_views()
            else:self.capture(0)
        def prepare():
            if not self.candidates:raise RuntimeError('No grasp candidates from one scan; inspect detection result')
            self.pick_world_object()
        def select():
            _,measured=self.pick_check()
            self.pick_open_fingers={name:measured[name] for name in
                (arm(self)+'_gripper_joint1',arm(self)+'_gripper_joint2')}
            self.phase='PICK_PLAN'
            for i,(g,target,pre,_) in enumerate(self.candidates):
                self.pick_check()
                if not 0<float(g[1])<=.08:continue
                try:
                    if getattr(self.a,'grasp_backend','graspnet') in ('yolo_obb','yolo_foundationpose') and not self.pick_candidate_reachable(target,pre):
                        self.log('PICK_REJECTED',index=i,reason='No collision-free exact IK for YOLO approach');continue
                    r=self.preview_one(pre)
                    if r.error_code.val!=1 or not r.trajectory.joint_trajectory.points:continue
                    state=self.pick_end_state(r.trajectory_start,r.trajectory)
                    # Read both coupled carriage positions from the same observation.
                    # Use both measured values from the completed open command.
                    state=self.pick_open_state(state)
                    approach=self.pick_cartesian(state,target)
                    lifted=target.copy();lifted[2,3]+=.05
                    lift=self.pick_cartesian(self.pick_end_state(state,approach),lifted)
                    plan=dict(index=i,target=target,pre=pre,lift=lifted)
                    if place:self.prepare_place(plan,self.pick_end_state(state,approach))
                    selected.update(plan)
                    from grasp_candidate_display import select_planned_grasp
                    select_planned_grasp(self,i,target)
                    self.log('PICK_SELECTED',index=i,width=float(g[1]),score=float(g[0]),target=target.tolist())
                    return selected
                except RuntimeError as exc:self.log('PICK_REJECTED',index=i,reason=str(exc))
            raise RuntimeError('No candidate has a complete collision-checked approach and lift')
        def approach(plan):
            self.phase='PICK_APPROACH';self.execute(plan['pre'],self.pick_right);self.settle(self.pick_right)
            req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE
            start=self.pick_live_start(self.pick_service(self.pick_scene,req).scene.robot_state)
            self.pick_run_trajectory(self.pick_cartesian(start,plan['target']))
        def lift(plan):
            from rebot_vr_mock.grasp_geometry import fk
            _,q=self.pick_check();self.pick_contact_tcp=fk(self.model,q)[arm(self)+'_tcp']
            self.phase='PICK_LIFT'
            self.pick_attach_object()
            req=GetPlanningScene.Request();req.components.components=PlanningSceneComponents.ROBOT_STATE|PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
            state=self.pick_live_start(self.pick_service(self.pick_scene,req).scene.robot_state)
            self.pick_run_trajectory(self.place_motion_plan(plan['lift'],state) if place else self.pick_cartesian(state,plan['lift']))
            self.verify_lift(self.pick_contact_tcp,self.specimen_world,self.pick_object.primitives[0].dimensions)
            self.phase='PICK_DONE';self.detail='Specimen observed after 5 cm lift.'
        if getattr(self.a,'grasp_backend','graspnet')=='yolo_foundationpose':self.assert_scan_empty()
        if plan_only:
            self.phase='CAPTURE'
            self.settle(self.pick_right)
            self.capture(0)
            prepare();select()
            self.phase='PICK_PLANNED'
            self.detail='Pick route planned from the stationary wrist view at the measured finger opening'
            return
        if scan_only:
            observe();capture();return
        run_single_pick(SimpleNamespace(observe=observe,capture=capture,prepare=prepare,select=select,
            open=lambda:self.pick_gripper(True),approach=approach,close=lambda:self.pick_gripper(False),lift=lift))
        if place:self.run_place(selected)
