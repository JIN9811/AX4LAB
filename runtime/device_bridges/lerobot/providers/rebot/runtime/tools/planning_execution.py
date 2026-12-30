"""MoveIt-only action proxy: validate retained commands and report real arrival.

No CAN ownership, enable, disable, reset, gain or feedforward writes. The existing
motor owner remains the only writer. Virtual JTC supplies interpolation only.
"""
import copy,json,math,time,threading,uuid
from functools import partial
from concurrent.futures import ThreadPoolExecutor
from rclpy.task import Future
import rclpy
from rclpy.node import Node
from rclpy.action import ActionServer,ActionClient,GoalResponse,CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import qos_profile_sensor_data
from control_msgs.action import FollowJointTrajectory as FJT
from control_msgs.msg import JointTrajectoryControllerState
from trajectory_msgs.msg import JointTrajectoryPoint
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from action_msgs.msg import GoalStatus
from rcl_interfaces.srv import GetParameters,SetParameters
from rcl_interfaces.msg import ParameterType,SetParametersResult
from rebot_vr_mock.planning_execution import DEFAULT_GOAL_TOLERANCE_RAD, validate_start, reached
from rebot_vr_mock.planning_model_state import check_held_bounds
from rebot_vr_mock.side_identity import SIDE_SCHEMA

from planning_gripper_execution import GripperExecution
from rebot_vr_mock.object_lease import ScanLease
from teaching_replay import ReplayCoordinator,ReplayPath
from error_recovery_policy import RecoveryGate

class PhysicalExecution(GripperExecution,Node):
    def __init__(self):
        super().__init__('physical_planning_execution')
        self.declare_parameter('local_trajectory',False)
        self.declare_parameter('relay_trajectory_velocity',False)
        self.action_workers=ThreadPoolExecutor(max_workers=4)
        self.replay=ReplayCoordinator();self.replay_goals={};self.replay_validating=False;self.replay_pending_commands=set();self.replay_pending_samplers=set()
        self.trajectory_ids={}
        self.planning_cancel_ids={}
        self.trajectory_pub=self.create_publisher(String,'/planning/trajectory_command',10)
        self.endpoint_pub=self.create_publisher(JointState,'/planning/trajectory_endpoint',1)
        self.declare_parameter('goal_tolerance_rad',DEFAULT_GOAL_TOLERANCE_RAD)
        self.declare_parameter('settle_timeout_s',2.)
        self.declare_parameter('feedback_timeout_s',.25)
        self.feedback_timeout=float(self.get_parameter('feedback_timeout_s').value)
        if not .05<=self.feedback_timeout<=1.:raise ValueError('feedback_timeout_s must be between 0.05 and 1 second')
        self.tolerance=float(self.get_parameter('goal_tolerance_rad').value)
        self.settle_timeout=float(self.get_parameter('settle_timeout_s').value)
        if not 0<self.tolerance<=math.radians(5.) or not 0<self.settle_timeout<=10:raise ValueError('Invalid arrival limits')
        self.lock=threading.RLock();self.started=time.monotonic()
        self.active={s:False for s in ('left','right')};self.reserved=set()
        self.held={};self.actual={};self.held_time=self.actual_time=self.output_time=-math.inf
        self.feedback_stamps={}
        self.sampled_positions={};self.sampled_time=-math.inf
        self.output={};self.group=ReentrantCallbackGroup()
        self.rearm_active=False
        self.rearm_hold=False
        self.rearm_condition=threading.Condition(self.lock)
        self.rearm_model=self.create_client(GetParameters,'/move_group/get_parameters',callback_group=self.group)
        self.create_service(Trigger,'/planning/rearm',self.rearm,callback_group=self.group)
        self.recovery_gate=RecoveryGate();self.recovery_frames={};self.recovery_heartbeat_stamp=0.
        self.create_service(SetParameters,'/planning/recovery/gate',self.recovery_gate_request,callback_group=self.group)
        self.create_subscription(String,'/planning/recovery/status',self.recovery_heartbeat,10,callback_group=self.group)
        self.create_subscription(JointState,'/hardware/accepted_targets',self.commands,1,callback_group=self.group)
        self.create_subscription(JointState,'/hardware/joint_states',self.measured,1,callback_group=self.group)
        self.create_subscription(String,'/hardware/output_status',self.status,10,callback_group=self.group)
        self.create_subscription(JointState,'/joint_states',self.sampled,qos_profile_sensor_data,callback_group=self.group)
        self.pub=self.create_publisher(String,'/vr/status',1)
        self.create_timer(.02,self.publish,callback_group=self.group)
        self.sampler_clients={};self.servers=[]
        self.reference_pubs={}
        for side in self.active:
            if self.get_parameter('relay_trajectory_velocity').value:
                self.reference_pubs[side]=self.create_publisher(JointState,f'/planning/{side}_joint_targets',1)
                self.create_subscription(JointTrajectoryControllerState,f'/{side}_arm_controller/controller_state',
                    lambda msg,s=side:self.relay_reference(s,msg),1,callback_group=self.group)
            self.sampler_clients[side]=ActionClient(self,FJT,f'/{side}_arm_controller/follow_joint_trajectory',callback_group=self.group)
            self.servers.append(ActionServer(self,FJT,f'/physical_{side}_arm_controller/follow_joint_trajectory',
                execute_callback=partial(self.execute_async,side),
                goal_callback=lambda g,s=side:self.goal(s,g),
                cancel_callback=lambda h,s=side:self.cancel_replay_goal(s,'arm',h),callback_group=self.group))
        self.init_gripper_execution()
        self.scan_lease=ScanLease()
        from planning_force import ForceExecution
        self.force=ForceExecution(self,validate_start)
        self.scan_lease_pub=self.create_publisher(String,'/planning/scan_lease/status',10)
        self.create_subscription(String,'/planning/scan_lease/request',self.scan_lease_request,10,callback_group=self.group)
        self.create_service(SetParameters,'/planning/prepare_teaching_replay',self.prepare_replay,callback_group=self.group)
    def recovery_heartbeat(self,msg):
        try:
            value=json.loads(msg.data)
            if not 0<=time.time()-value['timestamp']<2:return
            with self.lock:
                if value['timestamp']<=self.recovery_heartbeat_stamp:return
                self.recovery_heartbeat_stamp=value['timestamp']
                self.recovery_gate.heartbeat(value.get('attempt_id'),value.get('busy') and value.get('phase')=='HOMING',time.monotonic())
        except (ValueError,KeyError,TypeError):pass
    def recovery_gate_request(self,request,response):
        result=SetParametersResult(successful=False)
        try:
            if len(request.parameters)!=1 or request.parameters[0].name!='request' or request.parameters[0].value.type!=ParameterType.PARAMETER_STRING:raise ValueError('Expected request JSON')
            body=json.loads(request.parameters[0].value.string_value)
            if set(body)!={'op','attempt_id'}:raise ValueError('Expected op and attempt_id')
            with self.lock:
                busy=bool(self.reserved or self.gripper_reserved or any(self.active.values()) or self.replay.busy or self.replay_validating or self.replay_pending_commands or self.replay_pending_samplers)
                if body['op']=='claim':self.recovery_gate.claim(body['attempt_id'])
                elif body['op']=='release':self.recovery_gate.release(body['attempt_id'],busy)
                elif body['op']!='status' or self.recovery_gate.token!=body['attempt_id']:raise ValueError('Unknown or mismatched recovery reservation')
                result.successful=True;result.reason=json.dumps({'idle':not busy,'attempt_id':self.recovery_gate.token,'scan_reserved':self.scan_lease.token is not None})
        except (ValueError,KeyError,TypeError) as exc:result.reason=str(exc)
        response.results=[result];return response
    def scan_lease_request(self,msg):
        try:
            request=json.loads(msg.data)
            with self.lock:
                busy=bool(self.reserved or self.gripper_reserved or any(self.active.values()) or self.replay.busy or self.replay_validating or self.replay_pending_commands or self.replay_pending_samplers)
                reply=self.scan_lease.request(request['op'],request['token'],time.monotonic(),busy)
                reply['request_id']=request['request_id']
                self.scan_lease_pub.publish(String(data=json.dumps(reply)))
        except (ValueError,KeyError,TypeError):self.get_logger().warning('Invalid scan lease request')
    def relay_reference(self,side,msg):
        # Desired sampled trajectory, not the position-only mock feedback.
        out=JointState();out.header=msg.header;out.name=list(msg.joint_names)
        out.position=list(msg.reference.positions);out.velocity=list(msg.reference.velocities)
        self.reference_pubs[side].publish(out)
    def sample(self,msg):
        age=(self.get_clock().now().nanoseconds/1e9)-(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9)
        if not 0<=age<=self.feedback_timeout or len(msg.name)!=len(msg.position) or len(set(msg.name))!=len(msg.name):raise ValueError('Stale/incomplete joint message')
        if not all(math.isfinite(v) for v in msg.position):raise ValueError('Invalid joint values')
        return dict(zip(msg.name,msg.position))
    def observation_time(self,msg):
        age=self.get_clock().now().nanoseconds/1e9-(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9)
        return time.monotonic()-age
    def motor_sample(self,msg,field):
        # Reentrant callbacks can acquire the lock out of source order. An older
        # frame must neither invalidate a newer sample nor refresh its deadline.
        stamp=msg.header.stamp.sec*1_000_000_000 + msg.header.stamp.nanosec
        with self.lock:
            if 0 < stamp < self.feedback_stamps.get(field,0):
                return
            try:
                sample=self.sample(msg)
            except ValueError:
                setattr(self,field+'_time',-math.inf)
                return
            self.feedback_stamps[field]=stamp
            setattr(self,field,sample)
            setattr(self,field+'_time',self.observation_time(msg))
    def commands(self,msg):
        self.motor_sample(msg,'held')
    def measured(self,msg):
        self.motor_sample(msg,'actual')
    def sampled(self,msg):
        with self.lock:
            try:self.sampled_positions=self.sample(msg);self.sampled_time=self.observation_time(msg)
            except ValueError:self.sampled_time=-math.inf
    def status(self,msg):
        with self.rearm_condition:
            try:
                status=json.loads(msg.data)
                stamp=status.get('timestamp')
                if stamp is not None and stamp < self.output.get('timestamp',0):
                    return
                self.output=status
                self.output_time=time.monotonic()
            except (AttributeError,ValueError,TypeError):self.output_time=-math.inf
            self.rearm_condition.notify_all()

    def wait_rearm_status(self,predicate,*,after,timeout):
        with self.rearm_condition:
            def matches():
                status=self.output
                if self.output_time<=after or time.monotonic()-self.output_time>.75:
                    return False
                if (status.get('side_schema')!=SIDE_SCHEMA or not status.get('planning_support')
                        or status.get('fault') or status.get('feedback_errors') or status.get('released_sides')!=[]
                        or not status.get('enabled') or any(status.get('tracking',{}).values())
                        or status.get('recovery',{}).get('busy') or status.get('teaching_rearm')
                        or any(arm.get('phase')!='HOLD' for arm in status.get('teaching',{}).values())):
                    raise RuntimeError('Motor owner is no longer healthy, enabled and idle')
                return status.get('gravity_ready') and predicate(status)
            if not self.rearm_condition.wait_for(matches,timeout=timeout):
                raise RuntimeError('Timed out waiting for motor owner acknowledgement')

    def rearm(self,_request,response):
        with self.lock:
            if (self.rearm_active or self.reserved or self.gripper_reserved or any(self.active.values())
                    or self.replay.busy or self.replay_validating or self.replay_pending_commands
                    or self.replay_pending_samplers or self.recovery_gate.token or self.scan_lease.token):
                response.message='Planning is busy; leave the motor owner in its current state'
                return response
            self.rearm_active=True
        changed_mode=False
        try:
            self.wait_rearm_status(lambda status:True,after=time.monotonic(),timeout=5.)
            if self.count_publishers('/vr/status')!=1:
                raise RuntimeError('Planning status publisher is ambiguous')
            if not self.rearm_model.wait_for_service(timeout_sec=1.):
                raise RuntimeError('MoveIt model unavailable')
            model=self.wait(self.rearm_model.call_async(GetParameters.Request(names=['robot_description'])),2.)
            with self.lock:
                if time.monotonic()-self.held_time>self.feedback_timeout:
                    raise RuntimeError('No fresh retained target')
                if not check_held_bounds(model.values[0].string_value,self.held)['valid']:
                    raise RuntimeError('Retained target outside loaded MoveIt bounds')
                self.rearm_hold=True
                changed_mode=True
                phase_at=time.monotonic()
            self.wait_rearm_status(lambda status:status.get('vr_mode')=='HOLD',
                                   after=phase_at,timeout=3.)
            with self.lock:
                self.rearm_hold=False
                phase_at=time.monotonic()
            self.wait_rearm_status(lambda status:status.get('vr_mode')=='TELEOP' and not status.get('hold_requested'),
                                   after=phase_at,timeout=3.)
        except Exception as exc:
            with self.lock:
                if changed_mode:self.rearm_hold=True
            response.message=str(exc)
        else:
            response.success=True
            response.message='Both arms supported; planning armed, no trajectory sent'
        finally:
            with self.lock:self.rearm_active=False
        return response

    def ready(self,recovery_frame=''):
        now=time.monotonic();o=self.output
        return (not self.rearm_active and not self.rearm_hold
            and self.recovery_gate.allows(recovery_frame,o.get('recovery',{}),now)
            and now-self.held_time<=self.feedback_timeout and now-self.actual_time<=self.feedback_timeout and now-self.output_time<=.75
            and o.get('enabled') and not o.get('fault') and not o.get('hold_requested')
            and (not o.get('gravity_compensation') or o.get('gravity_ready'))
            and bool(o.get('local_trajectory',False))==bool(self.get_parameter('local_trajectory').value)
            and not o.get('feedback_errors') and o.get('planning_support') and o.get('side_schema')==SIDE_SCHEMA)
    def goal(self,side,g):
        try:
            if self.claim_replay_goal(side,'arm',g):return GoalResponse.ACCEPT
        except ValueError as exc:self.get_logger().error(str(exc));return GoalResponse.REJECT
        with self.lock:
            try:
                if self.replay.busy or self.replay_validating or self.replay_pending_commands or self.replay_pending_samplers:raise ValueError('Planning reserved by teaching replay or unresolved gripper acknowledgement')
                if not self.scan_lease.allows(g.trajectory.header.frame_id,time.monotonic()):raise ValueError('Planning reserved by object scan (or expired lease)')
                if side in self.reserved or not self.ready(g.trajectory.header.frame_id):raise ValueError('Physical owner unavailable, reserved, stale, or HOLD/fault active')
                names=g.trajectory.joint_names;points=g.trajectory.points
                if set(names)!={f'{side}_joint{i}' for i in range(1,7)} or not points:raise ValueError('Expected six arm joints')
                validate_start(names,points[0].positions,self.held)
                if self.get_parameter('local_trajectory').value:
                    if g.trajectory.header.stamp.sec or g.trajectory.header.stamp.nanosec:
                        raise ValueError('Only immediate buffered execution supported')
                    # Heavy spline validation runs in the owner's preparation
                    # worker before its ready acknowledgement, never under this
                    # feedback lock or in the ROS receive callback.
                previous=-1.
                for p in points:
                    seconds=p.time_from_start.sec+p.time_from_start.nanosec/1e9
                    if len(p.positions)!=6 or not all(math.isfinite(v) for v in p.positions) or seconds<0 or seconds<=previous:raise ValueError('Invalid trajectory samples')
                    previous=seconds
                self.reserved.add(side)
                self.recovery_frames[side]=g.trajectory.header.frame_id
                return GoalResponse.ACCEPT
            except (ValueError,KeyError) as exc:
                self.get_logger().error(f'{side}: {exc}')
                return GoalResponse.REJECT
    def publish(self):
        with self.lock:
            if self.replay.expire(time.monotonic()):self.revoke_replay_locked(self.replay)
            warm=not self.rearm_hold and time.monotonic()-self.started>1
            force_targets=self.force.tick() if hasattr(self,'force') else {}
            allowed={s:warm and self.active[s] and self.recovery_gate.allows(self.recovery_frames.get(s,''),self.output.get('recovery',{}),time.monotonic()) for s in self.active}
            self.pub.publish(String(data=json.dumps(dict(backend='mock',side_schema=SIDE_SCHEMA,
                mode='TELEOP' if warm else 'HOLD',trajectory_ids=dict(self.trajectory_ids),force_targets=force_targets,
                recovery_attempt_id=self.recovery_gate.token,
                planning_cancel_ids=dict(self.planning_cancel_ids),allowed=allowed,grips=allowed,blocked={s:False for s in allowed}))))
    def cancel_to_measured_hold(self,side):
        # Repeat the event in status until replaced; the owner consumes it once.
        # Normal completion and faults never call this cancellation-only path.
        with self.lock:
            self.active[side]=False
            self.planning_cancel_ids[side]=uuid.uuid4().hex
            self.publish()
    def wait(self,future,timeout):
        end=time.monotonic()+timeout
        while rclpy.ok() and not future.done() and time.monotonic()<end:time.sleep(.01)
        if not future.done():raise RuntimeError('Virtual controller response timeout')
        return future.result()
    @staticmethod
    def trajectory_rows(trajectory):
        return [dict(t=p.time_from_start.sec+p.time_from_start.nanosec/1e9,
            q=list(p.positions),v=list(p.velocities),a=list(p.accelerations)) for p in trajectory.points]
    def local_send(self,side,identifier,op,**fields):
        self.trajectory_pub.publish(String(data=json.dumps(dict(side=side,id=identifier,op=op,**fields))))
    def execute_local(self,side,h):
        identifier=uuid.uuid4().hex;result=FJT.Result();result.error_code=FJT.Result.INVALID_GOAL
        try:
            with self.lock:
                if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical owner not ready')
                validate_start(h.request.trajectory.joint_names,h.request.trajectory.points[0].positions,self.held)
            self.local_send(side,identifier,'load',stamp=self.get_clock().now().nanoseconds/1e9,
                names=list(h.request.trajectory.joint_names),points=self.trajectory_rows(h.request.trajectory))
            timeout=time.monotonic()+2.
            while rclpy.ok():
                if h.is_cancel_requested:
                    h.canceled();result.error_string='Canceled before start';return result
                with self.lock:
                    b=self.output.get('local_trajectories',{}).get(side,{})
                    if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical owner unavailable during buffer transfer')
                if b.get('id')==identifier:
                    if b.get('state')=='ready':break
                    if b.get('state')!='loading':raise RuntimeError(b.get('error','Buffered trajectory rejected'))
                if time.monotonic()>timeout:raise RuntimeError('Trajectory acknowledgement timeout; no motion authorized')
                time.sleep(.01)
            with self.lock:self.trajectory_ids[side]=identifier;self.active[side]=True
            names=h.request.trajectory.joint_names;last=h.request.trajectory.points[-1]
            duration=last.time_from_start.sec+last.time_from_start.nanosec/1e9
            deadline=time.monotonic()+duration+self.settle_timeout+2.;settle=None;reached_since=None
            while rclpy.ok():
                if h.is_cancel_requested:
                    self.cancel_to_measured_hold(side)
                    h.canceled();result.error_string='Canceled; measured-position HOLD requested';return result
                now=time.monotonic()
                with self.lock:
                    if not self.scan_lease.allows(h.request.trajectory.header.frame_id,time.monotonic()):raise RuntimeError('Scan lease expired; cancel this trajectory and retain support')
                    if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical owner fault/HOLD or stale feedback; retaining HOLD')
                    b=dict(self.output.get('local_trajectories',{}).get(side,{}));applied=dict(self.held);actual=dict(self.actual)
                if b.get('id')!=identifier or b.get('state') in ('rejected','canceled'):
                    raise RuntimeError('Local trajectory no longer active; retained HOLD')
                fb=FJT.Feedback();fb.header.stamp=self.get_clock().now().to_msg();fb.joint_names=names
                fb.desired.positions=[applied[n] for n in names];fb.actual.positions=[actual[n] for n in names]
                fb.error.positions=[a-b for a,b in zip(fb.desired.positions,fb.actual.positions)];h.publish_feedback(fb)
                if b.get('state')=='done':
                    if settle is None:settle=now+self.settle_timeout
                    if reached(names,last.positions,applied,actual,self.tolerance):
                        if reached_since is None:reached_since=now
                        if now-reached_since>=.1:
                            h.succeed();result.error_code=0;result.error_string='Measured endpoint reached';return result
                    else:reached_since=None
                    if now>settle:
                        result.error_code=FJT.Result.GOAL_TOLERANCE_VIOLATED
                        raise RuntimeError('Measured endpoint not reached; final MIT support retained')
                if now>deadline:raise RuntimeError('Local execution deadline exceeded; retained HOLD')
                time.sleep(.02)
        except Exception as exc:
            result.error_string=str(exc);self.get_logger().error(f'{side}: {exc}');h.abort();return result
        finally:
            self.local_send(side,identifier,'cancel')
            with self.lock:
                self.active[side]=False;self.trajectory_ids.pop(side,None);self.reserved.discard(side)
    async def execute_async(self,side,h):
        # Keep ROS reception single-threaded and short. Blocking action/result
        # waits run outside the executor so they cannot stall feedback delivery.
        result=Future(executor=self.executor)
        job=self.action_workers.submit(self.execute,side,h)
        def finished(future):
            try:result.set_result(future.result())
            except Exception as exc:result.set_exception(exc)
        job.add_done_callback(finished)
        return await result
    def prepare_replay(self,request,response):
        result=SetParametersResult(successful=False)
        try:
            if len(request.parameters)!=1 or request.parameters[0].name!='request' or request.parameters[0].value.type!=ParameterType.PARAMETER_STRING:
                raise ValueError('Expected one request JSON string')
            body=json.loads(request.parameters[0].value.string_value)
            if body.get('op')=='cancel':
                if set(body)!={'op','id'}:raise ValueError('Cancel requires matching replay ID')
                with self.lock:
                    self.replay.cancel(body['id'],'Replay canceled');self.revoke_replay_locked(self.replay);self.publish()
                result.successful=True;result.reason=body['id']
            else:
                with self.lock:
                    if self.replay_validating or self.replay.busy or self.reserved or self.gripper_reserved or any(self.active.values()) or self.replay_pending_commands or self.replay_pending_samplers:raise ValueError('Planning already reserved or gripper acknowledgement unresolved')
                    if not self.ready() or self.scan_lease.token is not None:raise ValueError('Replay requires healthy idle planning owner')
                    self.replay_validating=True
                try:
                    candidate=ReplayCoordinator();candidate.prepare(body,0.)
                    candidate.sampler=None if self.get_parameter('local_trajectory').value else {'start_ns':None,'goals':{},'clocks':{},'primed':set(),'opened':False}
                    with self.lock:
                        if not self.ready():raise ValueError('Physical feedback unavailable after replay validation')
                        self.validate_replay_starts(candidate)
                        candidate.expires=time.monotonic()+body['ttl_s'];self.replay=candidate
                finally:
                    with self.lock:self.replay_validating=False
                result.successful=True;result.reason=candidate.identifier
        except (ValueError,TypeError,KeyError,AttributeError) as exc:result.reason=str(exc)
        response.results=[result];return response
    def validate_replay_starts(self,cohort):
        for path in cohort.paths.values():
            if path.kind=='arm':validate_start(path.names,path.rows[0][1],self.held)
            elif any(abs(self.actual.get(n,math.inf)-q)>.0008 for n,q in zip(path.names,path.rows[0][1])):
                raise ValueError('Gripper replay start no longer matches measured opening')
    @staticmethod
    def replay_path_message(goal):
        tr=goal.trajectory
        if tr.header.stamp.sec or tr.header.stamp.nanosec or any(p.accelerations or p.effort for p in tr.points):
            raise ValueError('Prepared replay requires immediate q/v samples without acceleration/effort')
        return {'joint_names':list(tr.joint_names),'points':[{'time_from_start_s':p.time_from_start.sec+p.time_from_start.nanosec/1e9,
            'positions':list(p.positions),'velocities':list(p.velocities)} for p in tr.points]}
    def claim_replay_goal(self,side,kind,goal):
        controller=f'physical_{side}_{kind}_controller'
        with self.lock:
            cohort=self.replay
            if self.replay_validating or (self.replay_pending_commands or self.replay_pending_samplers) and not cohort.busy:raise ValueError('Replay validation or gripper acknowledgement pending')
            if cohort.identifier is None:return False
            busy=cohort.busy
        try:
            path=ReplayPath(controller,self.replay_path_message(goal))
            matched=controller in cohort.paths and cohort.paths[controller].matches(path)
        except ValueError:
            if not busy:return False
            with self.lock:self.fail_replay_locked(cohort,'Replay goal shape mismatch')
            raise
        with self.lock:
            if cohort is not self.replay:raise ValueError('Replay reservation changed during validation')
            if not busy and not matched:return False
            try:
                if not matched or not self.ready():raise ValueError('Replay q/v/t mismatch or physical owner unavailable')
                cohort.reserve(controller,time.monotonic())
                self.replay_goals[controller]=cohort
                (self.reserved if kind=='arm' else self.gripper_reserved).add(side)
                return True
            except ValueError:
                if cohort.busy:self.fail_replay_locked(cohort,'Replay peer rejected; no further cohort motion')
                raise
    def cancel_replay_goal(self,side,kind,handle):
        with self.lock:
            cohort=self.replay_goals.get(f'physical_{side}_{kind}_controller')
            if cohort:self.fail_replay_locked(cohort,'Replay action canceled')
        return CancelResponse.ACCEPT
    def fail_replay_locked(self,cohort,reason):
        if cohort.state not in ('failed','complete'):
            cohort.cancel(cohort.identifier,reason);self.revoke_replay_locked(cohort);self.publish()
    def revoke_replay_locked(self,cohort):
        for side,identifier in cohort.arm_ids.items():
            self.active[side]=False;self.trajectory_ids.pop(side,None)
            # Cancel the scoped buffered path; the owner retains its current
            # impedance target. Never use torque OFF or the global HOLD service.
            if getattr(cohort,'sampler',None) is None:self.local_send(side,identifier,'cancel')
            else:
                entry=cohort.sampler['goals'].get(side)
                if entry is not None and not entry[1].done():entry[0].cancel_goal_async()
        if not cohort.inflight:
            for controller,path in cohort.paths.items():
                self.replay_goals.pop(controller,None)
                (self.reserved if path.kind=='arm' else self.gripper_reserved).discard(path.side)
    def replay_ready(self,cohort,controller,buffer_id=None):
        with self.lock:
            if cohort is not self.replay:raise RuntimeError('Replay cohort replaced')
            cohort.ready(controller,buffer_id)
            if cohort.can_activate():
                if not self.ready():raise RuntimeError('Physical feedback unavailable before replay activation')
                self.validate_replay_starts(cohort)
                if cohort.sampler is not None:
                    if cohort.sampler['start_ns'] is None:cohort.sampler['start_ns']=self.get_clock().now().nanoseconds+1500000000
                else:self.activate_replay_locked(cohort)
    def activate_replay_locked(self,cohort):
        if not self.ready():raise RuntimeError('Physical feedback unavailable before replay activation')
        self.validate_replay_starts(cohort);cohort.activate(time.monotonic())
        if cohort.sampler is None:
            self.trajectory_ids.update(cohort.arm_ids)
            for side in cohort.arm_ids:self.active[side]=True
            self.publish()
        # The default owner can otherwise consume stale virtual fingers when
        # an arm gate opens. Confirm every initial replay finger target first.
    def replay_gripper_primed(self,cohort,side):
        with self.lock:
            if cohort.state!='active':raise RuntimeError(cohort.reason or 'Replay stopped during initial gripper command')
            if cohort.sampler is None:return
            cohort.sampler['primed'].add(side)
            if cohort.sampler['primed']==set(cohort.arm_ids) and not cohort.sampler['opened']:
                if not self.ready() or self.get_clock().now().nanoseconds>cohort.sampler['start_ns']-100000000:raise RuntimeError('Replay initial gripper acknowledgement missed shared start')
                self.validate_replay_starts(cohort)
                cohort.sampler['opened']=True
                for selected in cohort.arm_ids:self.active[selected]=True
                self.publish()
    def replay_clock(self,cohort,side):
        if cohort.sampler is None:return dict(self.output.get('local_trajectories',{}).get(side,{}))
        if not cohort.sampler['opened']:return {'id':cohort.arm_ids[side],'state':'running','elapsed':0.}
        clock=cohort.sampler['clocks'].get(side)
        if clock is None:
            if self.get_clock().now().nanoseconds>cohort.sampler['start_ns']+int(self.feedback_timeout*1e9):raise RuntimeError('Replay sampler timing feedback unavailable')
            return {'id':cohort.arm_ids[side],'state':'ready','elapsed':0.}
        if clock['state']!='done' and time.monotonic()-clock['received']>self.feedback_timeout:raise RuntimeError('Replay sampler timing feedback stale')
        return dict(clock)
    def replay_sampler_feedback(self,cohort,side,message):
        with self.lock:
            if cohort is not self.replay or cohort.state!='active':return
            old=cohort.sampler['clocks'].get(side)
            if old is not None and old['state']=='done':return  # Terminal result owns the final clock despite queued feedback.
            feedback=message.feedback;desired=feedback.desired
            source_ns=feedback.header.stamp.sec*1000000000+feedback.header.stamp.nanosec
            # JTC emits negative desired time while waiting for a future start;
            # transport can deliver that sample after the start has passed.
            if source_ns<cohort.sampler['start_ns']:return
            age_ns=self.get_clock().now().nanoseconds-source_ns
            if not 0<=age_ns<=int(self.feedback_timeout*1e9):
                self.fail_replay_locked(cohort,'Stale sampler trajectory feedback');return
            elapsed=desired.time_from_start.sec+desired.time_from_start.nanosec/1e9
            path=cohort.paths[f'physical_{side}_arm_controller']
            if set(feedback.joint_names)!=set(path.names) or elapsed<0 or elapsed>path.duration+1e-6 or old is not None and elapsed<old['elapsed']:
                self.fail_replay_locked(cohort,f'Invalid or backwards sampler replay clock: side={side}, elapsed={elapsed}, duration={path.duration}, previous={None if old is None else old["elapsed"]}, names={list(feedback.joint_names)}');return
            cohort.sampler['clocks'][side]={'id':cohort.arm_ids[side],'state':'running','elapsed':min(elapsed,path.duration),'received':time.monotonic()}
    def replay_sampler_terminal(self,future):
        try:
            result=future.result()
            if result.status not in (GoalStatus.STATUS_SUCCEEDED,GoalStatus.STATUS_CANCELED,GoalStatus.STATUS_ABORTED):return
        except Exception:return
        with self.lock:self.replay_pending_samplers.discard(future)
    def replay_sampler_accepted(self,cohort,side,future):
        try:goal=future.result()
        except Exception:return
        with self.lock:
            if goal.accepted:
                terminal=goal.get_result_async();self.replay_pending_samplers.add(terminal)
                cohort.sampler['goals'][side]=(goal,terminal)
                terminal.add_done_callback(self.replay_sampler_terminal)
                if cohort.state!='prepared':goal.cancel_goal_async()
            self.replay_pending_samplers.discard(future)
    def execute_replay_sampler_arm(self,side,handle,cohort):
        controller=f'physical_{side}_arm_controller';result=FJT.Result();result.error_code=FJT.Result.INVALID_GOAL
        try:
            client=self.sampler_clients[side]
            if not client.wait_for_server(timeout_sec=.5):raise RuntimeError('Replay trajectory sampler unavailable')
            self.synchronize_sampler(side,handle,client)
            self.replay_ready(cohort,controller,uuid.uuid4().hex)
            while rclpy.ok():
                with self.lock:
                    if handle.is_cancel_requested:self.fail_replay_locked(cohort,'Replay canceled during sampler preparation')
                    if cohort.expire(time.monotonic()):self.revoke_replay_locked(cohort)
                    if cohort.state!='prepared' or not self.ready():raise RuntimeError(cohort.reason or 'Replay sampler preparation unavailable')
                    start_ns=cohort.sampler['start_ns']
                    if start_ns is not None:break
                time.sleep(.01)
            goal=copy.deepcopy(handle.request);goal.trajectory.header.stamp.sec=start_ns//1000000000;goal.trajectory.header.stamp.nanosec=start_ns%1000000000
            with self.lock:
                if cohort.state!='prepared':raise RuntimeError('Replay stopped before sampler dispatch')
                pending=client.send_goal_async(goal,feedback_callback=partial(self.replay_sampler_feedback,cohort,side))
                self.replay_pending_samplers.add(pending)
            pending.add_done_callback(partial(self.replay_sampler_accepted,cohort,side))
            accepted=self.wait(pending,1.)
            if not accepted.accepted:raise RuntimeError('Replay trajectory sampler rejected goal')
            # All virtual goals must accept with a margin before their shared
            # future start. No hardware output opens for a missing/rejected peer.
            while rclpy.ok():
                with self.lock:
                    if cohort.state=='active':break
                    if cohort.state!='prepared' or not self.ready():raise RuntimeError(cohort.reason or 'Replay sampler unavailable before activation')
                    if self.get_clock().now().nanoseconds>start_ns-100000000:raise RuntimeError('Replay sampler acceptance missed shared start deadline')
                    if set(cohort.sampler['goals'])==set(cohort.arm_ids):
                        if any(terminal.done() for _,terminal in cohort.sampler['goals'].values()):raise RuntimeError('Replay sampler terminated before shared start')
                        self.activate_replay_locked(cohort);break
                time.sleep(.01)
            self.await_replay_activation(cohort,handle)
            path=cohort.paths[controller];terminal=cohort.sampler['goals'][side][1]
            deadline=time.monotonic()+path.duration+self.settle_timeout+3.5;done_at=None;settled=None
            while rclpy.ok():
                with self.lock:
                    if handle.is_cancel_requested:self.fail_replay_locked(cohort,'Replay canceled')
                    if cohort.state!='active' or not self.ready():raise RuntimeError(cohort.reason or 'Replay sampler physical feedback unavailable')
                    applied=dict(self.held);actual=dict(self.actual)
                    if terminal.done():
                        done=terminal.result()
                        if done.status!=GoalStatus.STATUS_SUCCEEDED or done.result.error_code!=0:raise RuntimeError('Replay sampler did not complete successfully')
                        cohort.sampler['clocks'][side]={'id':cohort.arm_ids[side],'state':'done','elapsed':path.duration,'received':time.monotonic()}
                    elif self.get_clock().now().nanoseconds>=start_ns:self.replay_clock(cohort,side)
                now=time.monotonic()
                if terminal.done():
                    if done_at is None:done_at=now
                    if reached(path.names,path.rows[-1][1],applied,actual,self.tolerance):
                        if settled is None:settled=now
                        if now-settled>=.1:handle.succeed();result.error_code=0;result.error_string='Measured sampler replay arm endpoint reached';return result
                    else:settled=None
                    if now-done_at>self.settle_timeout:raise RuntimeError('Replay sampler arm endpoint not reached')
                if now>deadline:raise RuntimeError('Replay sampler execution deadline exceeded')
                time.sleep(.02)
            raise RuntimeError('ROS stopped during sampler replay')
        except Exception as exc:
            with self.lock:self.fail_replay_locked(cohort,str(exc))
            result.error_string=str(exc)
            if handle.is_cancel_requested:handle.canceled()
            else:handle.abort()
            return result
        finally:self.finish_replay_goal(cohort,controller)
    def await_replay_activation(self,cohort,handle):
        while rclpy.ok():
            with self.lock:
                if handle.is_cancel_requested:self.fail_replay_locked(cohort,'Replay canceled before activation')
                if cohort.expire(time.monotonic()):self.revoke_replay_locked(cohort)
                if not self.ready():self.fail_replay_locked(cohort,'Physical feedback unavailable while waiting for replay peers')
                if cohort.state=='active':return
                if cohort.state!='prepared':raise RuntimeError(cohort.reason or 'Replay stopped')
            time.sleep(.01)
        raise RuntimeError('ROS stopped before replay activation')
    def finish_replay_goal(self,cohort,controller):
        with self.lock:
            cohort.complete(controller)
            if cohort.state in ('failed','complete'):self.revoke_replay_locked(cohort);self.publish()
    def execute_replay_arm(self,side,handle,cohort):
        if cohort.sampler is not None:return self.execute_replay_sampler_arm(side,handle,cohort)
        controller=f'physical_{side}_arm_controller';identifier=uuid.uuid4().hex;result=FJT.Result();result.error_code=FJT.Result.INVALID_GOAL
        try:
            with self.lock:
                if cohort.state!='prepared' or not self.ready():raise RuntimeError('Replay no longer prepared')
                cohort.arm_ids[side]=identifier
            self.local_send(side,identifier,'load',stamp=self.get_clock().now().nanoseconds/1e9,names=list(handle.request.trajectory.joint_names),points=self.trajectory_rows(handle.request.trajectory))
            deadline=time.monotonic()+min(120.,max(2.,len(handle.request.trajectory.points)*.003))
            while rclpy.ok():
                with self.lock:
                    if handle.is_cancel_requested:self.fail_replay_locked(cohort,'Replay canceled during buffer loading')
                    if cohort.state!='prepared' or not self.ready():raise RuntimeError(cohort.reason or 'Physical owner unavailable during replay preparation')
                    buffer=dict(self.output.get('local_trajectories',{}).get(side,{}))
                if buffer.get('id')==identifier:
                    if buffer.get('state')=='ready':break
                    if buffer.get('state')!='loading':raise RuntimeError(buffer.get('error','Replay buffer rejected'))
                if time.monotonic()>deadline:raise RuntimeError('Replay buffer acknowledgement timeout')
                time.sleep(.01)
            self.replay_ready(cohort,controller,identifier);self.await_replay_activation(cohort,handle)
            path=cohort.paths[controller];deadline=time.monotonic()+path.duration+self.settle_timeout+2.;settled=None;done_at=None
            while rclpy.ok():
                with self.lock:
                    if handle.is_cancel_requested:self.fail_replay_locked(cohort,'Replay canceled')
                    if cohort.state!='active' or not self.ready():raise RuntimeError(cohort.reason or 'Physical owner unavailable during replay')
                    buffer=dict(self.output.get('local_trajectories',{}).get(side,{}));applied=dict(self.held);actual=dict(self.actual)
                if buffer.get('id')!=identifier or buffer.get('state') not in ('ready','running','done'):raise RuntimeError('Replay buffer no longer active')
                now=time.monotonic()
                if buffer.get('state')=='done':
                    if done_at is None:done_at=now
                    if reached(path.names,path.rows[-1][1],applied,actual,self.tolerance):
                        if settled is None:settled=now
                        if now-settled>=.1:handle.succeed();result.error_code=0;result.error_string='Measured replay arm endpoint reached';return result
                    else:settled=None
                    if now-done_at>self.settle_timeout:raise RuntimeError('Replay arm endpoint not reached')
                if now>deadline:raise RuntimeError('Replay arm execution deadline exceeded')
                time.sleep(.02)
            raise RuntimeError('ROS stopped during replay')
        except Exception as exc:
            with self.lock:self.fail_replay_locked(cohort,str(exc))
            result.error_string=str(exc)
            if handle.is_cancel_requested:handle.canceled()
            else:handle.abort()
            return result
        finally:self.finish_replay_goal(cohort,controller)
    def synchronize_sampler(self,side,h,client):
        """Reseed only the virtual controller; keep this arm's output closed.

        An accepted JTC goal is not a joint-state acknowledgement. A reused JTC
        may still publish its old pose when output opens, taking an out-of-bounds
        recovery joint inward before the actual plan starts. Its return to the
        plan would then be rejected correctly by the motor owner's limit check.
        """
        names=h.request.trajectory.joint_names
        with self.lock:
            if self.active[side]:raise RuntimeError('Sampler synchronization requires closed output')
            validate_start(names,h.request.trajectory.points[0].positions,self.held)
            target=[self.held[n] for n in names]
        seed=FJT.Goal();seed.trajectory.joint_names=list(names)
        for ns in (0,50000000):
            p=JointTrajectoryPoint();p.positions=list(target)
            p.velocities=[0.]*len(names);p.accelerations=[0.]*len(names)
            p.time_from_start.nanosec=ns;seed.trajectory.points.append(p)
        started=time.monotonic();goal=self.wait(client.send_goal_async(seed),1.)
        if not goal.accepted:raise RuntimeError('Sampler HOLD synchronization rejected; output remains closed')
        future=None
        try:
            future=goal.get_result_async();deadline=time.monotonic()+1.;matched_since=None
            while rclpy.ok():
                if h.is_cancel_requested:raise RuntimeError('Canceled during sampler synchronization; output remains closed')
                now=time.monotonic()
                with self.lock:
                    if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical feedback lost during sampler synchronization')
                    validate_start(names,target,self.held)
                    fresh=started<=self.sampled_time<=now and now-self.sampled_time<=self.feedback_timeout
                    matched=fresh and all(abs(self.sampled_positions.get(n,math.inf)-v)<=1e-4 for n,v in zip(names,target))
                if future.done():
                    result=future.result()
                    if result.status!=GoalStatus.STATUS_SUCCEEDED or result.result.error_code!=0:
                        raise RuntimeError('Sampler HOLD synchronization failed; output remains closed')
                    if matched:
                        if matched_since is None:matched_since=now
                        # Expire pre-seed joint messages at the motor owner's
                        # existing 100 ms reference-age limit before opening it.
                        if now-matched_since>=.1:return
                    else:matched_since=None
                if now>=deadline:raise RuntimeError('Sampler HOLD feedback not confirmed; output remains closed')
                time.sleep(.01)
        finally:
            if future is None or not future.done():goal.cancel_goal_async()
    def execute(self,side,h):
        with self.lock:cohort=self.replay_goals.get(f'physical_{side}_arm_controller')
        if cohort:return self.execute_replay_arm(side,h,cohort)
        if self.endpoint_pub.get_subscription_count():
            path=h.request.trajectory
            self.endpoint_pub.publish(JointState(name=list(path.joint_names),position=list(path.points[-1].positions)))
        if self.get_parameter('local_trajectory').value:return self.execute_local(side,h)
        delegated=None;result=FJT.Result();result.error_code=FJT.Result.INVALID_GOAL
        try:
            with self.lock:
                if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical feedback no longer ready')
                validate_start(h.request.trajectory.joint_names,h.request.trajectory.points[0].positions,self.held)
            client=self.sampler_clients[side]
            if not client.wait_for_server(timeout_sec=.5):raise RuntimeError('Trajectory sampler unavailable')
            self.synchronize_sampler(side,h,client)
            with self.lock:
                if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical feedback no longer ready')
                validate_start(h.request.trajectory.joint_names,h.request.trajectory.points[0].positions,self.held)
            delegated=self.wait(client.send_goal_async(h.request),1.)
            if not delegated.accepted:raise RuntimeError('Trajectory sampler rejected goal')
            with self.lock:self.active[side]=True
            future=delegated.get_result_async()
            names=h.request.trajectory.joint_names;last=h.request.trajectory.points[-1]
            duration=last.time_from_start.sec+last.time_from_start.nanosec/1e9
            deadline=time.monotonic()+duration+self.settle_timeout+1.
            settle_deadline=None;in_tolerance_since=None
            while rclpy.ok():
                if h.is_cancel_requested:
                    delegated.cancel_goal_async();self.cancel_to_measured_hold(side)
                    h.canceled();result.error_string='Canceled; measured-position HOLD requested';return result
                now=time.monotonic()
                with self.lock:
                    if not self.scan_lease.allows(h.request.trajectory.header.frame_id,time.monotonic()):raise RuntimeError('Scan lease expired; cancel this trajectory and retain support')
                    if not self.ready(h.request.trajectory.header.frame_id):raise RuntimeError('Physical owner fault/HOLD or stale feedback; retaining HOLD')
                    applied=dict(self.held);actual=dict(self.actual)
                fb=FJT.Feedback();fb.header.stamp=self.get_clock().now().to_msg();fb.joint_names=names
                fb.desired.positions=list(last.positions)
                fb.actual.positions=[actual[n] for n in names]
                fb.error.positions=[a-b for a,b in zip(last.positions,fb.actual.positions)]
                h.publish_feedback(fb)
                if future.done():
                    sampled=future.result()
                    if sampled.status!=GoalStatus.STATUS_SUCCEEDED or sampled.result.error_code!=FJT.Result.SUCCESSFUL:
                        raise RuntimeError('Trajectory sampler did not complete successfully')
                    if settle_deadline is None:settle_deadline=now+self.settle_timeout
                    if reached(names,last.positions,applied,actual,self.tolerance):
                        if in_tolerance_since is None:in_tolerance_since=now
                        if now-in_tolerance_since>=.1:
                            h.succeed();result.error_code=FJT.Result.SUCCESSFUL;result.error_string='Measured endpoint reached';return result
                    else:in_tolerance_since=None
                    if now>=settle_deadline:
                        result.error_code=FJT.Result.GOAL_TOLERANCE_VIOLATED
                        errors={n:round(math.degrees(a-actual[n]),3) for n,a in zip(names,last.positions)}
                        raise RuntimeError(f'Endpoint not reached within {self.tolerance} rad; error_deg={errors}; final MIT target retained')
                if now>deadline:raise RuntimeError('Execution deadline exceeded; retained HOLD')
                time.sleep(.02)
        except Exception as exc:
            if delegated is not None and delegated.accepted:delegated.cancel_goal_async()
            result.error_string=str(exc);self.get_logger().error(f'{side}: {exc}')
            h.abort();return result
        finally:
            with self.lock:self.active[side]=False;self.reserved.discard(side)

def main():
    rclpy.init();n=PhysicalExecution();executor=MultiThreadedExecutor(num_threads=4);executor.add_node(n)
    try:executor.spin()
    except KeyboardInterrupt:pass
    finally:
        # Publish closed authorization, never torque OFF.
        with n.lock:n.active={s:False for s in n.active}
        n.publish();executor.shutdown(timeout_sec=2);n.action_workers.shutdown(wait=True);n.destroy_node()
        if rclpy.ok():rclpy.shutdown()
if __name__=='__main__':main()
