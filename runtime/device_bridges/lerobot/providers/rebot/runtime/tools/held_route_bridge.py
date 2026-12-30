"""Live snapshot -> isolated full plan -> existing physical MoveIt services."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import base64,copy,hashlib,json,math,time,uuid
from pathlib import Path
import numpy as np
from rclpy.serialization import serialize_message,deserialize_message
from rosidl_runtime_py.convert import message_to_ordereddict
from rcl_interfaces.srv import GetParameters,SetParameters
from rcl_interfaces.msg import Parameter,ParameterValue,ParameterType
from moveit_msgs.msg import PlanningScene,AttachedCollisionObject,CollisionObject,RobotTrajectory,DisplayTrajectory
from moveit_msgs.srv import GetPlanningScene,ApplyPlanningScene,GetStateValidity
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from std_msgs.msg import Header,String
from std_srvs.srv import SetBool
from rebot_vr_mock.held_route import validate_route,execute_stages
from rebot_vr_mock.single_pick import ClosureEvidence
from rebot_vr_mock.point_place import release_check
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.planning_gripper import trajectory_target
from rebot_vr_mock.hardware_observation import positions_to_joints
from grasp_place import matrix
from scan_motion import pose
from held_route_runtime import run_planner
from held_pose_motion import HeldPoseMotion
from held_visual_feedback import HeldVisualFeedback
from specimen_observation import verify
from rebot_vr_mock.held_route_rebase import pose_intent

ROOT=Path(__file__).resolve().parents[1]
SPECIMEN='grasp_search_specimen'


def trajectory(stage):
    tr=RobotTrajectory();tr.joint_trajectory.joint_names=list(stage['joint_names'])
    for q,t in zip(stage['positions'],stage['times']):
        ns=round(float(t)*1e9)
        tr.joint_trajectory.points.append(JointTrajectoryPoint(positions=list(map(float,q)),time_from_start=Duration(sec=ns//10**9,nanosec=ns%10**9)))
    return tr


def environment_snapshot(scene):
    """Normalize a scene for field comparison without copying read-only meshes."""
    value = copy.copy(scene)
    value.robot_state = type(scene.robot_state)()
    value.allowed_collision_matrix = type(scene.allowed_collision_matrix)()
    value.object_colors = []
    value.world = copy.copy(scene.world)
    value.world.collision_objects = [copy.copy(obj) for obj in scene.world.collision_objects if obj.id != SPECIMEN]
    # MoveIt can reorder the world and rebase a collision object's origin
    # onto its first primitive. Compare the same observed boxes in world
    # coordinates, retaining the full dimensions and all other obstacles.
    value.world.collision_objects.sort(key=lambda obj: obj.id)
    for obj in value.world.collision_objects:
        if obj.id == 'utm_platen_other_returns' and not (obj.meshes or obj.planes or obj.subframe_names):
            origin = matrix(obj.pose)
            obj.primitive_poses = [pose(np.round(origin @ matrix(p), 12)) for p in obj.primitive_poses]
            obj.pose = pose(np.eye(4))
    # MoveIt also exports live preview TFs here. Only frames referenced by
    # collision geometry belong to the environment; world-frame CAD is already
    # fully positioned and must not change when a bed preview is smoothed.
    frames = {obj.header.frame_id for obj in value.world.collision_objects}
    if scene.world.octomap.octomap.data:
        frames.update((scene.world.octomap.header.frame_id, scene.world.octomap.octomap.header.frame_id))
    frames.difference_update(('', 'world'))
    value.fixed_frame_transforms = [copy.copy(tf) for tf in scene.fixed_frame_transforms
                                   if tf.header.frame_id in frames or tf.child_frame_id in frames]
    for entity in (*value.world.collision_objects, *value.fixed_frame_transforms):
        entity.header = Header(frame_id=entity.header.frame_id)
    value.name = ''
    value.is_diff = False
    return value


def environment_signature(scene):
    # CDR alignment padding may differ even when every ROS field is identical.
    # Compare canonical field values so only a real scene change invalidates it.
    payload=json.dumps(message_to_ordereddict(environment_snapshot(scene)),sort_keys=True,
                       separators=(',',':'),allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


class HeldRouteBridge:
    def init_held_routes(self,group):
        self.route_parameters=self.create_client(GetParameters,'/move_group/get_parameters',callback_group=group)
        self.force_motion=self.create_client(SetParameters,'/planning/force_motion',callback_group=group)
        self.route_gripper_positions={side:self.create_client(SetParameters,'/hardware/planning_gripper_position/'+side,callback_group=group) for side in ('left','right')}
        self.route_lease_token=None;self.route_lease_reply={};self.route_lease_inflight=False
        self.route_lease_file=self.a.output/'route-lease.json'
        self.route_cleanup_token=json.loads(self.route_lease_file.read_text())['token'] if self.route_lease_file.exists() else None
        self.route_lease_pub=self.create_publisher(String,'/planning/scan_lease/request',10)
        # A camera callback or the planning-scene service may occupy all of
        # Search's executor threads. Keep this clock on the live status executor.
        self.route_lease_ack=0.
        self.route_lease_rejected=False
        clock=self.target_receiver.node
        clock.create_subscription(String,'/planning/scan_lease/status',self.on_route_lease_reply,10)
        clock.create_timer(.5,self.renew_route_lease)
        p=self.a.output/'held-cad.json'
        if p.exists():
            data=json.loads(p.read_text())
            self.held_cad={'attachment':deserialize_message(base64.b64decode(data['attachment_cdr']),AttachedCollisionObject),'reference':np.array(data['reference'])}
    def save_held_cad(self):
        p=self.a.output/'held-cad.json'
        if self.held_cad is None:p.unlink(missing_ok=True);return
        self.held_cad['reference']=matrix(pose(self.held_cad['reference']))
        data={'attachment_cdr':base64.b64encode(serialize_message(self.held_cad['attachment'])).decode(),'reference':self.held_cad['reference'].tolist()}
        temp=p.with_suffix('.tmp');temp.write_text(json.dumps(data,indent=2));temp.replace(p)
    def on_route_lease_reply(self,msg):
        try:data=json.loads(msg.data)
        except (ValueError,TypeError):return
        if data.get('op')=='renew' and data.get('token')==self.route_lease_token:
            self.route_lease_rejected=not data.get('accepted')
            if not self.route_lease_rejected:self.route_lease_ack=time.monotonic()
        # An outstanding heartbeat must never overwrite a matching claim or
        # release reply before the worker has read it.
        if data.get('request_id')!='heartbeat':self.route_lease_reply=data
        if data.get('op')=='release' and data.get('token')==self.route_cleanup_token and (data.get('accepted') or data.get('owner') is None):
            self.route_cleanup_token=None;self.route_lease_file.unlink(missing_ok=True)
    def renew_route_lease(self):
        if self.route_lease_inflight:return
        token=self.route_lease_token or self.route_cleanup_token
        if token:self.route_lease_pub.publish(String(data=json.dumps({'op':'renew' if self.route_lease_token else 'release','token':token,'request_id':'heartbeat'})))
    def route_lease(self,op):
        if op=='claim' and self.route_cleanup_token:raise RuntimeError('Previous route reservation cleanup is still pending')
        token=self.route_lease_token or uuid.uuid4().hex;request_id=uuid.uuid4().hex
        self.route_lease_inflight=True
        try:
            if op=='claim':
                self.route_lease_file.write_text(json.dumps({'token':token}));self.route_cleanup_token=token
            self.route_lease_pub.publish(String(data=json.dumps({'op':op,'token':token,'request_id':request_id})))
            deadline=time.monotonic()+4
            while time.monotonic()<deadline:
                r=self.route_lease_reply
                if r.get('request_id')==request_id and r.get('token')==token:
                    if not r.get('accepted'):
                        if op=='renew' and r.get('owner')==token and r.get('stale'):
                            return False
                        raise RuntimeError('Route reservation rejected: '+str(r))
                    self.route_lease_token=token if op!='release' else None;self.route_cleanup_token=None
                    self.route_lease_ack=time.monotonic() if op!='release' else 0.
                    self.route_lease_rejected=False
                    if op=='release':self.route_lease_file.unlink(missing_ok=True)
                    return True
                time.sleep(.02)
            raise RuntimeError('Route reservation unconfirmed')
        finally:self.route_lease_inflight=False
    def refresh_view_lease(self):
        """Repair only our own expired reservation before an empty departure."""
        if not self.route_lease_rejected and time.monotonic()-self.route_lease_ack<1.5:
            return
        if not self.route_lease_token or self.moving or self.goal is not None or self.stop_event.is_set():
            raise RuntimeError('Not stationary for observation reservation renewal')
        if self.route_lease('renew'):
            return
        # An expired token is still owned until the controller accepts an
        # explicit idle release. Never resubmit a dispatched trajectory.
        self.assert_scan_empty()
        self.pick_check()
        self.route_lease('release')
        self.route_lease('claim')
        self.log('MTC_VIEW_LEASE_REACQUIRED',side=self.side)
    def finish_route_lease(self):
        try:
            if self.goal:
                self.await_future(self.goal.cancel_goal_async(),3,ignore_stop=True)
                self.await_future(self.goal.get_result_async(),5,ignore_stop=True)
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                state,_=self.state()
                if not any(state.get('tracking',{}).values()):
                    try:
                        self.route_lease('release');self.moving=False;self.goal=None;return
                    except RuntimeError:pass
                time.sleep(.05)
            self.log('ROUTE_LEASE_CLEANUP_FAILED',message='Reservation release will retry when proxy is idle; token persisted')
        except Exception as exc:self.log('ROUTE_LEASE_CLEANUP_FAILED',message=str(exc))
        finally:
            if self.route_lease_token:self.route_cleanup_token=self.route_lease_token
            self.route_lease_token=None  # Retry release, never renew a failed job.
    def route_scene(self):
        planner = getattr(self, 'pick_planner', None)
        if planner is not None and callable(getattr(planner, 'scene', None)):
            return planner.scene(self.stop_event.is_set)
        q=GetPlanningScene.Request();q.components.components=1023
        return self.pick_service(self.pick_scene,q).scene
    def route_side(self,side):
        self.side=side;self.other='right' if side=='left' else 'left'
        self.pick_finger=self.pick_fingers[side];self.pick_gripper_model=self.pick_gripper_models[side]
        frames=fk(self.model,{});self.tcp_camera=np.linalg.inv(frames[side+'_tcp'])@frames[side+'_camera_color_optical_frame']
        _,q=self.state(True);self.pick_right={k:v for k,v in q.items() if k.startswith(self.other+'_')}
    def route_seed(self,context,folder):
        _,measured=self.state(True)
        for i,key in enumerate(context['start'].joint_state.name):
            if '_gripper_' in key:context['start'].joint_state.position[i]=measured[key]
        scene=self.route_scene();scene.robot_state=copy.deepcopy(context['start']);scene.robot_state.is_diff=False
        names=['robot_description','robot_description_semantic','planning_recovery_joint_names','planning_recovery_lower','planning_recovery_upper']
        p=self.pick_service(self.route_parameters,GetParameters.Request(names=names)).values
        if len(p)!=5 or not p[0].string_value or not p[1].string_value:raise RuntimeError('Current robot model unavailable')
        seed=dict(schema='rebot.held-seed.v1',holder=self.side,point=context['point'].tolist(),face=context['up_face'],timestamp=time.time(),
            scene_cdr=base64.b64encode(serialize_message(scene)).decode(),description=dict(zip(names[:2],[v.string_value for v in p[:2]])),
            recovery=dict(zip(names[2:],[list(p[2].string_array_value),list(p[3].double_array_value),list(p[4].double_array_value)])))
        preferred=self.a.output/'preferred-pose-route.json'
        if preferred.exists():
            from rebot_vr_mock.held_route_rebase import reuse_pose_intents
            seed=reuse_pose_intents(seed,json.loads(preferred.read_text()),matrix(pose(context['reference'])))
        folder.mkdir(parents=True,exist_ok=True);path=folder/'seed.json';path.write_text(json.dumps(seed,indent=2))
        return hashlib.sha256(path.read_bytes()).hexdigest(),environment_signature(scene)
    def place_held_route(self,plan_only=False,all_faces=False):
        owner,_=self.state(True)
        if owner.get('local_trajectory'):raise RuntimeError('Held routes require the existing MoveIt sampler mode; local_trajectory is unsupported')
        if self.point_release_pending:raise RuntimeError('Previous release requires reconciliation')
        if not all_faces and self.place_face is None:raise RuntimeError('Choose an UP face number')
        attached=payload_attachments(self.route_scene().robot_state)
        if len(attached)!=1 or attached[0].object.id!=SPECIMEN or attached[0].link_name not in ('left_tcp','right_tcp'):
            raise RuntimeError('One current specimen holder required')
        # A previous receiver approach changes the UI side even if transfer never
        # happened. Placement always belongs to the actual scene attachment.
        self.route_side(attached[0].link_name.removesuffix('_tcp'))
        context=self.point_place_context(up_face=(self.place_face or 1))
        folder=self.run_dir/'complete-route';seed_hash,environment=self.route_seed(context,folder)
        self.phase='PLACE_ROUTE_PLAN';self.detail='Planning full direct / one-transfer / two-transfer route'
        result=run_planner(ROOT,folder,'all' if all_faces else self.place_face,cancelled=self.stop_event.is_set)
        if all_faces:
            self.log('ALL_FACE_ROUTES',results=result);self.phase='PLACE_PLANNED';self.detail='All six held-face routes planned; no motion';return
        validate_route(result,seed_hash,context['point'],self.place_face)
        self.log('FULL_ROUTE_PLANNED',face=self.place_face,handovers=result['handovers'],stages=len(result['stages']),collision_samples=result['collision_samples'])
        if plan_only:
            self.paths.publish(DisplayTrajectory(model_id='dual_rebot_rs',trajectory_start=context['start'],trajectory=[trajectory(s) for s in result['stages'] if s['kind']=='motion']))
            self.phase='PLACE_PLANNED';self.detail=f"Complete placement planned ({result['handovers']} transfers); no motion";return
        self.route_lease('claim')
        ops=PhysicalRoute(self,context,result,environment)
        try:
            execute_stages(result,ops)
            self.phase='PLACE_DONE';self.detail='Placed requested face, retreated and returned home'
            self.log('FULL_ROUTE_DONE',face=result['face'],handovers=result['handovers'])
        except Exception:
            # A transfer can leave both grippers holding. Never run an automatic
            # home/open/torque-off on an ambiguous ownership or release failure.
            self.log('FULL_ROUTE_FAILED',holder=ops.holder,dual_contact=ops.dual_contact)
            if ops.dual_contact or self.point_release_pending:self.recovery_required=True
            raise
        finally:
            self.finish_route_lease();self.refresh_place_face()


class PhysicalRoute(HeldVisualFeedback,HeldPoseMotion):
    def __init__(self,node,context,route,environment):
        self.n=node;self.context=context;self.route=route;self.environment=environment
        self.expected=dict(route.get('start_state',{}))
        for stage in route.get('stages',[]):
            if stage['kind']=='motion' and '_gripper_' not in stage['joint_names'][0]:
                stage['pose_intent']=pose_intent(stage,node.model)
        self.holder=route['initial_holder'];self.attachment=copy.deepcopy(context['attachment'])
        self.relative=np.array(context['relative']);self.dims=context['dimensions'];self.dual_contact=False;self.closed_at=None;self.released=None
    @staticmethod
    def geometry_close(a,b,message,position_tolerance_m=.003):
        from scipy.spatial.transform import Rotation
        if np.linalg.norm(a[:3,3]-b[:3,3])>position_tolerance_m or Rotation.from_matrix(a[:3,:3]@b[:3,:3].T).magnitude()>math.radians(3):
            raise RuntimeError(message+'; current grasp retained')
    def check_transfer_geometry(self,donor,receiver,relative):
        _,q=self.n.state(True);frames=fk(self.n.model,q)
        donor_relative=getattr(self,'transfer_donor_relative',self.relative) if self.holder==receiver else self.relative
        self.geometry_close(frames[donor+'_tcp']@donor_relative,frames[receiver+'_tcp']@relative,'Grasp geometry changed after audit')
        self.check_grasp_quality(donor,receiver,relative,measured=q)
    def check_grasp_quality(self,donor,receiver,relative,*,measured):
        # The trajectory seed deliberately retains arm targets. Clearance must
        # instead use the measured arm AND finger positions from one sample.
        from rebot_vr_mock.handover_grasp import HandoverGeometry
        if not hasattr(self,'_grasp_geometry'):
            self._grasp_geometry=HandoverGeometry(self.n.model,ROOT/'src/rebot_vr_mock')
        frames=fk(self.n.model,measured);world=frames[receiver+'_tcp']@relative
        try:
            quality=self._grasp_geometry.evaluate(donor,np.linalg.inv(world)@frames[donor+'_tcp'],
                np.linalg.inv(relative),[measured[donor+'_gripper_joint'+str(i)] for i in (1,2)],
                [measured[receiver+'_gripper_joint'+str(i)] for i in (1,2)],float(self.dims[0]))
        except ValueError as exc:raise RuntimeError('Measured handover grasp: '+str(exc)) from exc
        self.n.log('MEASURED_HANDOVER_QUALITY',donor=donor,receiver=receiver,**quality)
        return quality
    def confirm_receiver(self,receiver):
        evidence=ClosureEvidence();end=time.monotonic()+2.
        while time.monotonic()<end:
            if self.n.stop_event.is_set():raise RuntimeError('Canceled; donor remains closed')
            s,_=self.n.state(True);raw=s['raw'][receiver][6]
            _,joints=positions_to_joints(receiver,s['raw'][receiver])
            width=sum(joints[-2:])
            if raw<=.15 or not self.contact_width_matches(width,float(self.dims[0])):
                raise RuntimeError('Receiver contact lost; donor remains closed')
            if evidence.update(raw,s['timestamp']):return
            time.sleep(.03)
        raise RuntimeError('Fresh stable receiver contact unavailable; donor remains closed')
    @staticmethod
    def contact_width_matches(width,edge):
        # The box is the outer CAD envelope. Each pad can contact a porous
        # surface up to 3 mm inside it; a wider obstruction is not equivalent.
        return bool(np.isfinite([width,edge]).all() and width>.005 and edge-.006-1e-9<=width<=edge+.003)
    def audit_remaining(self,scene,holder,remaining,contacts):
        n=self.n;source=json.loads((n.run_dir/'complete-route/seed.json').read_text())
        source.update(holder=holder,scene_cdr=base64.b64encode(serialize_message(scene)).decode(),
                      remaining_stages=copy.deepcopy(remaining),pose_replan=True,contact_sides=contacts,timestamp=time.time())
        folder=n.run_dir/('route-audit-'+uuid.uuid4().hex[:8]);folder.mkdir();payload=json.dumps(source,indent=2).encode();(folder/'seed.json').write_bytes(payload)
        result=run_planner(ROOT,folder,self.route['face'],cancelled=n.stop_event.is_set)
        validate_route(result,hashlib.sha256(payload).hexdigest(),self.context['point'],self.route['face'],released=holder is None)
        if len(result['stages'])!=len(remaining):raise RuntimeError('Remaining-route audit changed stage count')
        for old,new in zip(remaining,result['stages']):old.clear();old.update(new)
        n.log('MEASURED_ROUTE_REVALIDATED',holder=holder,stages=len(remaining),collision_samples=result['collision_samples'])
    def scene_state(self):
        self.n.route_side(self.holder or self.n.side)
        state=self.n.place_state();_,measured=self.n.state(True)
        for i,key in enumerate(state.joint_state.name):
            if '_gripper_' in key:state.joint_state.position[i]=measured[key]
        return state
    def check(self,stage):
        n=self.n
        if n.stop_event.is_set():raise RuntimeError('Canceled; current grippers remain holding')
        n.state(True)
        scene=n.route_scene()
        if environment_signature(scene)!=self.environment:raise RuntimeError('Environment changed since whole-route planning')
        state=self.scene_state();q=dict(zip(state.joint_state.name,state.joint_state.position))
        expected=self.expected
        if any(abs(q[k]-v)>1e-4 for k,v in expected.items() if k.startswith(('left_joint','right_joint'))):
            raise RuntimeError('Retained target changed outside this placement operation')
        if self.holder:
            from held_place import attachment_geometry
            a,r,d=attachment_geometry(state,self.holder)
            if not np.allclose(r,self.relative,atol=1e-8,rtol=0) or not np.allclose(d,self.dims,atol=1e-8,rtol=0):raise RuntimeError('Held attachment changed')
            if stage['kind']=='motion':self.contact_scene(stage['contact_sides'])
        n.phase='PLACE_'+stage['name'].upper();n.detail='Executing complete route: '+stage['name']
        n.log('FULL_ROUTE_STAGE',stage=stage['name'],side=stage.get('side'),holder=self.holder)
    def validate_motion(self,stage,state=None):
        n=self.n;state=copy.deepcopy(state or self.scene_state());q=dict(zip(state.joint_state.name,state.joint_state.position))
        names=stage['joint_names'];positions=np.array(stage['positions'])
        if '_gripper_' in names[0]:positions=np.vstack([[q[k] for k in names],positions])
        for a,b in zip(positions,positions[1:]):
            scale=np.array([.001 if '_gripper_' in k else .002 for k in names]);steps=max(1,int(np.ceil(np.max(abs(b-a)/scale))))
            for ratio in np.linspace(0,1,steps+1):
                if n.stop_event.is_set():raise RuntimeError('Canceled during route validation')
                v=dict(q);v.update(zip(names,a+(b-a)*ratio));state.joint_state.name=list(v);state.joint_state.position=list(v.values())
                checked=n.pick_service(n.place_validity,GetStateValidity.Request(robot_state=state))
                if not checked.valid:raise RuntimeError('Actual finger/attachment geometry collides: '+stage['name'])
        return state
    def set_gripper(self,stage,closing=False):
        n=self.n;n.route_side(stage['side']);sent=time.time();evidence=ClosureEvidence()
        target=0. if closing else trajectory_target(stage['side'],stage['joint_names'],stage['positions'][-1])
        n.log('HELD_GRIPPER_COMMAND',stage=stage['name'],side=stage['side'],target_degrees=float(np.rad2deg(target)))
        response=n.pick_service(n.route_gripper_positions[stage['side']],SetParameters.Request(parameters=[Parameter(name='motor_radians',value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE,double_value=target))]))
        if len(response.results)!=1 or not response.results[0].successful:raise RuntimeError('Gripper command rejected')
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            if n.stop_event.is_set():raise RuntimeError('Canceled; gripper target retained')
            s,q=n.pick_check();raw=s['raw'][stage['side']][6]
            if closing:
                if raw<=.10:return False
                if s['timestamp']>sent and evidence.update(raw,s['timestamp']):
                    self.closed_at=(stage['side'],time.monotonic());n.sync_pick_gripper();return True
            elif s['timestamp']>sent and abs(raw-target)<=.08:
                n.log('HELD_GRIPPER_ARRIVED',stage=stage['name'],side=stage['side'],motor_degrees=float(np.rad2deg(raw)))
                n.sync_pick_gripper();return True
            time.sleep(.03)
        raise RuntimeError('Measured gripper arrival/contact not confirmed')
    def contact_scene(self,sides,attachment=None):
        n=self.n;scene=n.route_scene();acm=scene.allowed_collision_matrix
        obj=copy.deepcopy(attachment or self.attachment)
        obj.touch_links=contact_names(sides)
        i=acm.entry_names.index(SPECIMEN)
        for j,name in enumerate(acm.entry_names):
            allowed=name in obj.touch_links
            acm.entry_values[i].enabled[j]=allowed;acm.entry_values[j].enabled[i]=allowed
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.robot_state.attached_collision_objects=[obj];diff.allowed_collision_matrix=acm
        if not n.pick_service(n.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:raise RuntimeError('Contact scene update rejected')
        self.attachment=obj
    def close(self,stage):
        self.verify_visual(stage)
        self.contact_scene([self.holder,stage['side']])
        _,measured=self.n.state(True);frames=fk(self.n.model,measured)
        actual=frames[self.holder+'_tcp']@self.relative
        target=frames[stage['side']+'_tcp']@np.array(self.route['stages'][self.route['stages'].index(stage)+1]['relative'])
        # Only the pre-close alignment has 5 mm room. The measured closing sweep,
        # contact width, grasp quality and post-transfer/release checks still run.
        self.geometry_close(actual,target,'Receiver approach differs from planned contact',position_tolerance_m=.005)
        sweep=copy.deepcopy(stage);sweep['positions']=[[measured[k] for k in stage['joint_names']],[0.,0.]];sweep['times']=[0.,1.]
        self.validate_motion(sweep)
        self.dual_contact=True
        if not self.set_gripper(stage,closing=True):return False
        actual=self.scene_state();q=dict(zip(actual.joint_state.name,actual.joint_state.position))
        width=q[stage['side']+'_gripper_joint1']+q[stage['side']+'_gripper_joint2']
        self.n.log('MEASURED_CONTACT_WIDTH',side=stage['side'],width_m=width,cad_edge_m=float(self.dims[0]))
        if not self.contact_width_matches(width,float(self.dims[0])):raise RuntimeError('Receiver obstruction differs from specimen width; donor remains closed')
        return True
    def transfer(self,stage,remaining):
        n=self.n;receiver=stage['holder'];donor=self.holder
        if not self.closed_at or self.closed_at[0]!=receiver:raise RuntimeError('Missing receiver contact')
        state=self.scene_state();_,measured=n.state(True);frames=fk(n.model,measured)
        world=frames[donor+'_tcp']@self.relative;relative=np.linalg.inv(frames[receiver+'_tcp'])@world
        self.check_grasp_quality(donor,receiver,relative,measured=measured)
        obj=copy.deepcopy(self.attachment);obj.link_name=receiver+'_tcp';obj.object.header.frame_id=receiver+'_tcp';obj.object.pose=pose(np.eye(4));obj.object.primitive_poses=[pose(relative)]
        # Audit every remaining segment with actual attachment geometry before
        # transferring ownership or opening the donor. Replan from current
        # retained support while preserving the original object/EE pose goals.
        future=n.route_scene();future.robot_state=copy.deepcopy(state);replace_payload(future.robot_state,[obj])
        self.audit_remaining(future,receiver,remaining,[donor,receiver])
        self.confirm_receiver(receiver)
        self.check_transfer_geometry(donor,receiver,relative)
        detach=AttachedCollisionObject(link_name=donor+'_tcp');detach.object.id=SPECIMEN;detach.object.operation=CollisionObject.REMOVE
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.robot_state.attached_collision_objects=[detach,obj]
        if not n.pick_service(n.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:raise RuntimeError('Measured attachment transfer rejected')
        self.transfer_donor_relative=self.relative.copy()
        self.holder=receiver;self.relative=relative;self.attachment=obj
        from held_place import attachment_geometry
        actual,r,d=attachment_geometry(n.route_scene().robot_state,receiver)
        if not np.allclose(r,relative,atol=1e-8,rtol=0):raise RuntimeError('Attachment transfer unconfirmed; both grippers retained')
        n.held_cad={'attachment':copy.deepcopy(actual),'reference':np.array(self.context['reference'])};n.save_held_cad()
        n.update_attached_visual(actual.object,actual.link_name)
        n.log('MEASURED_TRANSFER',donor=donor,receiver=receiver,world=world.tolist())
    def open(self,stage):
        self.validate_motion(stage)
        if stage['name']=='place_open':
            self.n.point_release_pending=True
            (self.n.a.output/'placement-release-pending.json').write_text(json.dumps({'side':self.holder,'point':self.context['point'].tolist()}))
        if stage['name']=='donor_open':
            self.confirm_receiver(self.holder)
            self.check_transfer_geometry(stage['side'],self.holder,self.relative)
        if stage['name']=='place_open':
            _,q=self.n.state(True);tcp=fk(self.n.model,q)[self.holder+'_tcp']
            self.geometry_close(tcp,self.release_tcp,'Placement moved after remaining-route audit')
            face=self.route['face'];release_check(tcp,self.relative,self.dims,self.context['point'],(face-1)//2,1 if face%2 else -1)
        self.set_gripper(stage)
        if stage['name']=='place_open':
            self.release_open_min=trajectory_target(self.holder,stage['joint_names'],stage['positions'][-1])-.08
        if stage['name']=='donor_open':self.contact_scene([self.holder]);self.dual_contact=False
    def check_release(self,stage):
        n=self.n;n.route_side(self.holder);_,q=n.pick_check();actual=fk(n.model,q)[self.holder+'_tcp']
        face=self.route['face'];info=release_check(actual,self.relative,self.dims,self.context['point'],(face-1)//2,1 if face%2 else -1)
        n.log('POINT_PLACE_ENDPOINT',**info)
        n.pick_open_fingers=dict(zip(stage['joint_names'],stage['positions'][-1]))
        from held_place import released_collision_checks
        self.released=released_collision_checks(n.released_scene(self.scene_state(),actual,self.context['point']))
        # Numerical tabletop clearance, consistent with the corrected CAD path.
        obj=next(o for o in self.released.world.collision_objects if o.id==SPECIMEN);obj.primitive_poses[0].position.z+=1e-6
        remaining=self.route['stages'][self.route['stages'].index(stage)+2:]
        self.audit_remaining(self.released,None,remaining,[])
        self.release_tcp=actual.copy()
    def verify_released(self,side):
        obj=next(o for o in self.released.world.collision_objects if o.id==SPECIMEN)
        target=matrix(obj.pose)@matrix(obj.primitive_poses[0])
        target[:2,3]=self.context['point'][:2]
        verify(self.n,'place',side,target,self.dims,tcp_before=self.release_tcp,cad=True,
               support_z=self.context['point'][2],level=True,face=self.route['face'],
               open_min=self.release_open_min)

    def release(self,stage):
        if self.released is None:raise RuntimeError('Release scene not checked')
        n=self.n;n.release_point_scene(self.released,self.context);n.point_release_pending=False
        (n.a.output/'placement-release-pending.json').unlink(missing_ok=True)
        n.held_cad=None;n.save_held_cad();self.holder=None;self.attachment=None
