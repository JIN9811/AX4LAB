"""Unchanged VR/mock JTC output -> RS motors. No SDK, pose mapping or IK here."""
import argparse,json,os,signal,time,math,copy,threading,uuid
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

from concurrent.futures import ThreadPoolExecutor,wait
import rclpy
from rclpy.signals import SignalHandlerOptions
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger,SetBool
from rcl_interfaces.srv import SetParameters
from rcl_interfaces.msg import SetParametersResult, ParameterType
from rebot_vr_mock.latest_telemetry import LatestTelemetry
from rebot_vr_mock.hardware_observation import PositionReader,resolve_channels,positions_to_joints
from rebot_vr_mock.hardware_hold import HoldSession,read_running_modes,MotorFault
from rebot_vr_mock.motor_recovery import MotorRecovery
from rebot_vr_mock.gravity_feedforward import GravityBlend
from rebot_vr_mock.teaching import TeachingControl
from rebot_vr_mock.local_trajectory import Trajectory,Playback
from rebot_vr_mock.hardware_gripper import GripperSession
from rebot_vr_mock.rs_status import RSStatus
from rebot_vr_mock.control import source_monotonic_time
from rebot_vr_mock.hardware_sink import SIDES,OutputLease,canonical_gripper,recovery_step
from rebot_vr_mock.side_identity import ADAPTER_SERIALS as SERIALS, SIDE_SCHEMA
from rebot_vr_mock.motor_lifecycle import can_ownership,session_running
from rebot_vr_mock.hardware_gripper import GripperControlConfig
from rebot_vr_mock.joint_interpolation import InterpolationConfig,JointInterpolator
from rebot_vr_mock.gripper_width import travel_profile
from rebot_vr_mock.gripper_coordinates import load_gripper_zeros,checked_gripper_resume,closed_relative_position,continuous_opening
from rebot_vr_mock.gripper_turn_reference import (TurnAnchor, NATIVE_RESUME_TOLERANCE,
    load_turn_reference, save_turn_reference, save_turn_samples, read_document)

class Reader(PositionReader):
    def __init__(self,channel,gripper_zero_native=0.,side=None,anchor=None):
        self.side=side
        self.profile=travel_profile(side)
        if self.profile and self.profile[0]!=gripper_zero_native:
            raise ValueError(f'{side}: travel calibration uses a different closed reference')
        self.previous_opening=anchor[0] if anchor else None
        self.last_sample=time.monotonic()
        self.gripper_zero_native=gripper_zero_native
        self.native_gripper_position=anchor[1] if anchor else None
        self.verify_turn_anchor=getattr(anchor,'verify_native',False)
        self.turn_sample=None
        super().__init__(channel)
    def read(self):
        q=super().read()
        native=canonical_gripper(q[6])
        now=time.monotonic()
        if getattr(self,'profile',None):
            # A stationary gripper does not lose its turn just because the
            # process paused. Persisted/paused references require an absolute
            # native match; normal fresh feedback still follows 2*pi wraps.
            if now-self.last_sample>1. or getattr(self,'verify_turn_anchor',False):
                previous_native=getattr(self,'native_gripper_position',None)
                if (previous_native is None or
                        abs(native-previous_native)>NATIVE_RESUME_TOLERANCE):
                    self.previous_opening=None
            self.native_gripper_position=native
            self.last_sample=now
            q[6]=continuous_opening(native,self.gripper_zero_native,self.profile[1],self.previous_opening)
            self.previous_opening=q[6]
            self.verify_turn_anchor=False
            # Replace atomically only after conversion succeeds. A later failed
            # read must not pair its native phase with an earlier opening.
            self.turn_sample=dict(opening_rad=q[6],native_rad=native,
                zero_native_rad=self.gripper_zero_native,open_travel_rad=self.profile[1],timestamp=time.time())
        else:
            self.native_gripper_position=native
            q[6]=closed_relative_position(native,self.gripper_zero_native)
        return q

def read_turn_anchors(status_path):
    """Recent handover samples, then guarded persistent references per side."""
    if not status_path:
        return {}
    path=Path(status_path)
    result=load_turn_reference(path,SERIALS,{s:travel_profile(s) for s in SERIALS})
    fresh={}
    for source in (path, path.with_name('gripper-manual-turn-reference.json')):
        if not source.exists():
            continue
        data=read_document(source)
        if (data.get('adapter_serials')!=SERIALS or data.get('fault') or
                not 0<=time.time()-data.get('timestamp',0)<5.):
            continue
        for side, coord in data.get('gripper_coordinates',{}).items():
            if side not in SERIALS or side in fresh or not isinstance(coord,dict):continue
            profile=travel_profile(side)
            values=data.get('raw',{}).get(side,[])
            if (profile and coord.get('open_travel_rad')==profile[1]
                    and coord.get('zero_native_rad')==profile[0] and len(values)==7
                    and not data.get('feedback_errors',{}).get(side)):
                angle=values[6]
                native=coord.get('native_rad')
                if (isinstance(angle,(int,float)) and isinstance(native,(int,float))
                        and math.isfinite(angle) and math.isfinite(native)
                        and abs(math.remainder(native-profile[0]-angle,math.tau))<1e-6):
                    fresh[side]=TurnAnchor(angle,native)
    result.update(fresh)
    return result


def turn_reference_status_path(args):
    if getattr(args,'status_file',None):return args.status_file
    state=getattr(args,'state_file',None)
    return Path(state).with_name('hardware-sink-status.json') if state else None


from rebot_vr_mock.planning_gripper import planning_gripper_target, position_target

class MotorSink(Node):
    def __init__(self,args):
        self.gripper_control=GripperControlConfig.from_args(args)
        super().__init__('rs_motor_output');self.args=args;self.lease=OutputLease()
        self.readers={};self.status_readers={};self.sessions={};self.grippers={}
        self.pool=ThreadPoolExecutor(max_workers=2);self.fault='';self.raw={};self.hold_requested=False;self.side_errors={}
        self.feedback_errors={}
        self.loop_timing={};self.arm_timing={};self.first_fault_timing={};self.startup_reset_result=''
        self.telemetry=LatestTelemetry()
        self.telemetry_process=None;self.gravity_ipc=None
        self.resume_targets={}
        self.exit_requested=False
        self.released_sides=set();self.manual_enable=getattr(args,'manual_enable',False)
        self.recovery_saved={};self.recovery_lease=None;self.recovery_home=False;self.recovery_stamps={}
        self.recovery_rearm=False
        self.load_control_state()
        self.recovery=MotorRecovery(self.persist_recovery,self.recovery_saved)
        if self.recovery.status()['phase'] in ('FAILED','CANCELED'):
            self.fault='Recovery incomplete: '+self.recovery.status()['message']
            self.side_errors['recovery']=self.fault;self.hold_requested=True
        self.teaching={s:TeachingControl() for s in SIDES}
        self.teaching_rearm=False;self.teaching_session=False;self.teaching_restore_hold=False
        self.planning_gripper_targets={}
        self.tracking={s:False for s in SIDES};self.last=time.monotonic();self.frames=0;self.refs=0
        self.arm_last={s:self.last for s in SIDES}
        self.normal_release={s:False for s in SIDES}
        self.planning_cancel_seen={};self.planning_cancel_pending=set()
        self.input_source=getattr(args,'input_source','direct')
        self.preserve_planning_support=getattr(args,'preserve_planning_support',False)
        self.local_trajectory=getattr(args,'local_trajectory',False)
        self.local_buffers={};self.local_errors={};self.local_ids={};self.local_seen=set();self.local_pending={}
        self.trajectory_pool=ThreadPoolExecutor(max_workers=1) if self.local_trajectory else None
        if self.local_trajectory:
            if not self.preserve_planning_support or self.input_source!='direct' or getattr(args,'trajectory_velocity',False):
                raise ValueError('Local trajectory requires direct planning, without state velocity relay')
            self.create_subscription(String,'/planning/trajectory_command',self.local_command,10)
        self.trajectory_velocity=getattr(args,'trajectory_velocity',False)
        if self.trajectory_velocity and (not self.preserve_planning_support or self.input_source!='direct'):
            raise ValueError('Trajectory velocity requires the direct MoveIt planning path')
        self.trajectory_samples={};self.reference_velocities={}
        if self.trajectory_velocity:
            for side in SIDES:
                self.create_subscription(JointState,f'/planning/{side}_joint_targets',
                    lambda msg,s=side:self.trajectory_reference(s,msg),1)
        self.gravity_enabled=getattr(args,'gravity_compensation',False)
        self.gravity=GravityBlend(.5)
        self.gravity_diagnostic={}
        self.gravity_lock=threading.RLock();self.gravity_observations={}
        self.gravity_waiting={};self.gravity_rearm=set();self.gravity_wait_count={s:0 for s in SIDES}
        gravity_address=getattr(args,'gravity_ipc_address',None)
        if gravity_address and not getattr(args,'command',None):
            if not self.gravity_enabled:raise ValueError('Gravity IPC requires gravity compensation')
            from rebot_vr_mock.gravity_ipc import GravityClient
            self.gravity_ipc=GravityClient(gravity_address)
        elif self.gravity_enabled:
            self.create_subscription(JointState,'/hardware/gravity_feedforward',self.gravity_reference,1)
        self.interpolation=InterpolationConfig(getattr(args,'command_interpolation','none'),
            getattr(args,'command_interpolation_duration_s',1/30))
        self.interpolators={s:JointInterpolator(self.interpolation.mode,self.interpolation.duration_s) for s in SIDES}
        self.reference_topic='/lerobot/targets' if self.input_source=='lerobot' else '/joint_states'
        if getattr(args,'isolated_telemetry',False) and not getattr(args,'command',None):
            from rebot_vr_mock.process_telemetry import ProcessTelemetry
            self.telemetry_process=ProcessTelemetry(Path(__file__).with_name('telemetry_publisher.py'))
            try:self.telemetry_process.wait_ready()
            except BaseException:
                self.telemetry_process.close();self.telemetry.close()
                if self.gravity_ipc:self.gravity_ipc.close()
                raise
            self.states=self.telemetry_process.publisher('states')
            self.commands=self.telemetry_process.publisher('commands')
            self.status_pub=self.telemetry_process.publisher('status')
            self.contact_pub=self.telemetry_process.publisher('contact')
        else:
            self.states=self.create_publisher(JointState,'/hardware/joint_states',1)
            self.commands=self.create_publisher(JointState,'/hardware/accepted_targets',1)
            self.status_pub=self.create_publisher(String,'/hardware/output_status',1)
            self.contact_pub=self.create_publisher(String,'/hardware/gripper_contact',1)
        self.create_subscription(JointState,self.reference_topic,self.reference,qos_profile_sensor_data)
        self.create_subscription(String,'/vr/status',self.vr_status,1)
        self.create_service(Trigger,'/hardware/hold',self.hold)
        self.create_subscription(String,'/planning/recovery/status',self.recovery_heartbeat,1)
        self.create_service(Trigger,'/hardware/recovery/start',self.recovery_start)
        self.create_service(Trigger,'/hardware/recovery/cancel',self.recovery_cancel)
        self.create_service(Trigger,'/hardware/recovery/finish',self.recovery_finish)
        self.create_service(SetBool,'/hardware/recovery/home_mode',self.recovery_home_mode)
        for side in SIDES:
            self.create_service(SetBool,f'/hardware/teach_gripper/{side}',lambda req,res,s=side:self.teach_finger(s,req,res))
            self.create_service(SetBool,f'/hardware/planning_gripper/{side}',lambda req,res,s=side:self.planning_finger(s,req,res))
            self.create_service(SetParameters,f'/hardware/planning_gripper_position/{side}',lambda req,res,s=side:self.planning_finger_position(s,req,res))
        for side in (*SIDES,'both'):
            self.create_service(SetBool,f'/hardware/teach/{side}',
                lambda req,res,s=side:self.teach(s,req,res))
            self.create_service(SetBool,f'/hardware/torque/{side}',
                lambda req,res,s=side:self.manual_torque(s,req,res))
            self.create_service(Trigger,f'/hardware/reset_errors/{side}',
                lambda req,res,s=side:self.reset_errors(s,req,res))
        try:
            selected=SERIALS
            if getattr(args,'command',None) and args.arm!='both':
                selected={args.arm:SERIALS[args.arm]}
            self.channels=resolve_channels(selected)
            zeros=load_gripper_zeros(getattr(args,'gripper_zero_file',
                Path(__file__).resolve().parents[1]/'config/gripper-zero.json'),selected.values())
            anchors=read_turn_anchors(turn_reference_status_path(args))
            for s,ch in self.channels.items():
                self.readers[s]=Reader(ch,zeros[SERIALS[s]],s,anchors.get(s))
                if args.drive:self.status_readers[s]=RSStatus(ch)
        except BaseException:self.close();raise
        if not getattr(args,'command',None):
            self.create_timer(.01,self.tick);self.create_timer(.25,self.report)
        self.get_logger().info(f'Output uses {self.reference_topic}; manual torque enable={self.manual_enable}; Quest Y holds')
    def teaching_busy(self):
        return any(mode.engaged for mode in self.teaching.values())

    def recovery_busy(self):
        return self.recovery.status()['busy']

    def persist_recovery(self,state):
        self.recovery_saved=state
        self.save_control_state()

    def recovery_authorized(self,phases,attempt=None):
        if self.recovery_lease is None:return False
        status,received=self.recovery_lease
        return (0<=time.monotonic()-received<2. and status.get('busy') is True and
            0<=time.time()-status.get('timestamp',float('-inf'))<2. and
            status.get('phase') in phases and status.get('attempt_id')==(attempt or self.recovery.status()['attempt_id']))

    def recovery_heartbeat(self,msg):
        try:
            status=json.loads(msg.data)
            if not isinstance(status,dict):raise ValueError('Invalid recovery heartbeat')
            source=status.get('timestamp');attempt=status.get('attempt_id')
            if (not isinstance(source,(int,float)) or isinstance(source,bool) or not math.isfinite(source) or
                    not 0<=time.time()-source<2. or not isinstance(attempt,str) or
                    source<self.recovery_stamps.get(attempt,float('-inf'))):
                raise ValueError('Stale or regressing recovery heartbeat')
            self.recovery_stamps[attempt]=source
            self.recovery_lease=(status,time.monotonic())
        except (ValueError,TypeError):self.recovery_lease=None
        if (self.recovery_busy() and self.recovery.status()['phase']=='READY' and
                self.recovery_authorized({'FINALIZING'})):
            self.recovery_home=False
            self.recovery.state['homing_allowed']=False
            self.hold(None,Trigger.Response(),cancel_recovery=False)
            return
        if self.recovery_busy() and not self.recovery_authorized({'RECOVERING','HOMING'}):
            self.recovery_cancel(None,Trigger.Response())

    def recovery_start(self,request,response):
        response.success=False
        try:
            if self.recovery_busy():
                response.success=True;response.message=json.dumps(self.recovery.status());return response
            if not self.args.drive or not self.preserve_planning_support or self.input_source!='direct':
                raise RuntimeError('Conditional recovery requires the existing planning motor owner')
            if not getattr(self.args,'state_file',None):raise RuntimeError('Durable motor state required for one-shot recovery')
            incident=self.recovery.incident
            if not incident:raise RuntimeError('No structured motor fault incident')
            attempt=uuid.uuid5(uuid.NAMESPACE_URL,'motor-recovery:'+incident['id']).hex
            if not self.recovery_authorized({'RECOVERING'},attempt):raise RuntimeError('Fresh matching RECOVERING coordinator lease required')
            if self.feedback_errors or self.teaching_busy():raise RuntimeError('Fresh feedback and idle HOLD required')
            if incident['side'] not in self.sessions or incident['side'] in self.released_sides:
                raise RuntimeError('Existing supported motor session required')
            self.hold(None,Trigger.Response())
            self.recovery.start()
            response.success=True;response.message=json.dumps(self.recovery.status())
        except Exception as exc:response.message=str(exc)
        return response

    def recovery_cancel(self,request,response):
        try:
            self.recovery_home=False
            self.recovery.cancel()
            self.hold(None,Trigger.Response(),cancel_recovery=False)
            response.success=True;response.message=json.dumps(self.recovery.status())
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def recovery_finish(self,request,response):
        try:
            self.recovery_home=False
            if self.recovery.status()['phase'] in MotorRecovery.ACTIVE:self.recovery.cancel()
            state=self.recovery.status()
            if state['phase'] in ('FAILED','CANCELED'):
                self.fault='Recovery incomplete: '+state['message']
                self.side_errors['recovery']=self.fault
            self.recovery.finish()
            self.hold(None,Trigger.Response(),cancel_recovery=False)
            self.recovery_rearm=True
            self.lease.status('HOLD',{s:False for s in SIDES},time.monotonic())
            self.lease.reference_time=float('-inf')
            self.save_control_state()
            response.success=True;response.message=json.dumps(self.recovery.status())
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def recovery_home_mode(self,request,response):
        try:
            if request.data:
                state=self.recovery.status()
                if (not state['busy'] or not state['homing_allowed'] or state['phase']!='READY' or self.fault or
                        self.feedback_errors or not self.recovery_authorized({'HOMING'})):
                    raise RuntimeError('Verified recovery and fresh HOMING lease required')
                self.recovery_home=True;self.hold_requested=False
                self.lease.status_time=self.lease.reference_time=float('-inf')
            else:
                self.recovery_home=False
                self.hold(None,Trigger.Response(),cancel_recovery=False)
            response.success=True;response.message=json.dumps(self.recovery.status())
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def check_recovery_lease(self):
        if not self.recovery_busy():return True
        state=self.recovery.status()
        phases={'HOMING'} if self.recovery_home else {'RECOVERING','HOMING','FINALIZING'} if state['phase']=='READY' else {'RECOVERING'}
        if not self.recovery_authorized(phases):
            self.recovery_cancel(None,Trigger.Response());return False
        return True

    def advance_recovery(self,observations):
        if not self.recovery_busy() or not self.check_recovery_lease():return
        state=self.recovery.status()
        if state['phase'] not in MotorRecovery.ACTIVE:return
        side,mid=state['side'],state['motor_id'];session=self.sessions.get(side)
        error=''
        now=self.recovery.clock()
        if (self.feedback_errors or set(observations)!=set(SIDES) or any(
                len(q)!=7 or not all(math.isfinite(v) for v in q) or not 0<=now-stamp<=.1
                for q,_,stamp in observations.values())):error='Fresh measured positions from both arms required'
        if self.released_sides or any(s.isolated-({mid} if arm==side else set()) for arm,s in self.sessions.items()):
            error='Recovery requires exactly one isolated supported arm joint'
        if any(g.isolated for g in self.grippers.values()):error='Gripper fault prevents automatic recovery'
        support=0. if session is None else session.feedforward[mid-1]
        if self.gravity_enabled:
            with self.gravity_lock:
                if not self.gravity_ready():error='Fresh settled gravity support required'
                else:support=self.gravity.step(side,session.feedforward,time.monotonic())[mid-1]
        report=None
        try:
            status=self.status_readers[side];status.drain();report=status.latest(mid)
        except Exception as exc:error='Fresh CAN status unavailable: '+str(exc)
        sample=observations.get(side,([],None,float('-inf')))
        self.recovery.tick(session,report,sample[0][:6],sample[2],support=support,error=error,
            permit=lambda:not self.exit_requested and self.recovery_authorized({'RECOVERING'}))
        after=self.recovery.status()
        if after['phase']=='READY' and state['phase']!='READY':
            # Keep the recovery interlock; only the scoped home may consume it.
            self.fault='';self.side_errors.clear();self.first_fault_timing.clear()
            self.hold_requested=True
            self.save_control_state()

    def teach(self,side,request,response):
        """Switch the existing CAN owner; never enable, disable or reset motors."""
        if self.recovery_busy():response.success=False;response.message='Recovery interlock active';return response
        response.success=False
        selected=SIDES if side=='both' else (side,)
        try:
            if side not in (*SIDES,'both'):raise ValueError('Unknown arm')
            if not request.data:
                for s in selected:self.teaching[s].request_stop()
                response.success=True;response.message='Returning to current-position HOLD; torque remains ON'
                return response
            if not self.args.drive or not self.preserve_planning_support or self.input_source!='direct':
                raise ValueError('Direct teaching requires the planning motor owner')
            if self.fault or self.feedback_errors:raise ValueError('Resolve motor/feedback fault before teaching')
            if not self.gravity_enabled or not self.gravity_ready():raise ValueError('Fresh settled gravity compensation required')
            if self.gravity_ipc is None and self.count_publishers('/hardware/gravity_feedforward')!=1:
                raise ValueError('Gravity source unavailable or ambiguous')
            if self.teaching_rearm:raise ValueError('Wait for the planning controller to become idle')
            if any(self.tracking.values()) or any(self.lease.allowed.values()) or self.local_pending or any(
                    b.state in ('ready','running') for b in self.local_buffers.values()):
                raise ValueError('Finish/cancel motion before teaching')
            if not 0<=time.monotonic()-self.lease.status_time<=.5:
                raise ValueError('Fresh idle planning status required')
            # Validate ALL requested sides before switching either one.
            now=time.monotonic()
            for arm in selected:
                session=self.sessions.get(arm);gripper=self.grippers.get(arm);q=self.raw.get(arm,[])
                if arm in self.released_sides or not session or not gripper or session.isolated or gripper.isolated:
                    raise ValueError(f'{arm}: healthy torque-ON arm and gripper required')
                if len(q)!=7 or not all(math.isfinite(x) for x in q) or not 0<=now-self.arm_last[arm]<=.1:
                    raise ValueError(f'{arm}: fresh measured joints required')
                if self.teaching[arm].phase=='EXITING':raise ValueError(f'{arm}: HOLD transition in progress')
            new_arms=[arm for arm in selected if not self.teaching[arm].engaged]
            previous_hold=self.hold_requested
            if not self.teaching_session:
                self.teaching_restore_hold=self.hold_requested
                self.teaching_session=True
            self.hold_requested=True
            self.planning_cancel_pending.clear();self.planning_gripper_targets.clear()
            # Freeze the existing grasp, including position error/impedance.
            # Returning None while tracking=True would capture a new opening.
            for gripper in self.grippers.values():gripper.tracking=False
            for ramp in self.interpolators.values():ramp.clear()
            self.lease.values={};self.lease.reference_time=float('-inf')
            self.reference_velocities.clear();self.trajectory_samples.clear()
            for arm in new_arms:self.teaching[arm].begin(self.sessions[arm])
            try:self.save_hold_targets()  # invalidate standard-gain resume before first compliant tick
            except OSError as exc:
                for arm in new_arms:self.teaching[arm]=TeachingControl()
                self.teaching_session=self.teaching_busy();self.hold_requested=previous_hold
                raise ValueError(f'Cannot invalidate HOLD snapshot: {exc}') from exc
            response.success=True;response.message=f'{side}: compliant teaching requested; wait for ACTIVE'
        except (ValueError,TypeError) as exc:response.message=str(exc)
        return response

    def finish_teaching_transition(self):
        if self.teaching_session and not self.teaching_busy():
            self.teaching_session=False
            self.hold_requested=self.teaching_restore_hold or bool(self.fault)
            self.teaching_rearm=True
            self.lease=OutputLease()
            self.planning_gripper_targets.clear()
            self.save_hold_targets()

    def teach_finger(self,side,request,response):
        """Explicit panel command; retain arm HOLD/teaching and the CAN owner."""
        if self.recovery_busy():response.success=False;response.message='Recovery interlock active';return response
        response.success=False
        try:
            if side not in SIDES:raise ValueError('Unknown gripper')
            if not self.args.drive or not self.preserve_planning_support or self.input_source!='direct':
                raise ValueError('Teaching gripper requires the planning motor owner')
            if self.fault or self.feedback_errors:raise ValueError('Resolve motor/feedback fault first')
            arm=self.sessions.get(side);gripper=self.grippers.get(side);q=self.raw.get(side,[])
            if side in self.released_sides or not arm or not gripper or arm.isolated or gripper.isolated:
                raise ValueError('Healthy torque-ON arm and gripper required')
            if self.teaching_rearm or self.teaching[side].phase not in ('HOLD','ACTIVE'):
                raise ValueError('Wait for teaching/HOLD transition')
            now=time.monotonic()
            if len(q)!=7 or not all(math.isfinite(x) for x in q) or not 0<=now-self.arm_last[side]<=.1:
                raise ValueError('Fresh measured gripper required')
            if any(self.tracking.values()) or any(self.lease.allowed.values()) or self.local_pending or any(
                    b.state in ('ready','running') for b in self.local_buffers.values()):
                raise ValueError('Finish/cancel execution before using teaching gripper')
            if not self.teaching_busy() and not 0<=now-self.lease.status_time<=.5:
                raise ValueError('Fresh idle planning status required')
            target=planning_gripper_target(request.data,True,True,False,False,side=side)
            self.planning_gripper_targets.pop(side,None)
            # Existing teaching/idle loop returns None. Mark non-tracking so it
            # retains this explicit target instead of recapturing measured q.
            gripper.target=target;gripper.tracking=False
            response.success=True;response.message='Accepted; check measured opening/contact'
        except ValueError as exc:response.message=str(exc)
        return response

    def planning_finger(self,side,request,response):
        try:
            if self.recovery_busy():raise ValueError('Recovery interlock active')
            target=planning_gripper_target(request.data,self.preserve_planning_support,
                side in self.grippers and side not in self.released_sides,
                bool(self.fault),self.hold_requested or self.teaching_busy() or self.teaching_rearm,side=side)
            self.planning_gripper_targets[side]=target
            response.success=True;response.message='Accepted by existing motor owner; check measured opening/contact'
        except ValueError as exc:response.success=False;response.message=str(exc)
        return response
    def planning_finger_position(self,side,request,response):
        result=SetParametersResult(successful=False)
        try:
            if self.recovery_busy():raise ValueError('Recovery interlock active')
            if len(request.parameters)!=1 or request.parameters[0].name!='motor_radians' or request.parameters[0].value.type!=ParameterType.PARAMETER_DOUBLE:
                raise ValueError('Expected motor_radians double')
            target=position_target(request.parameters[0].value.double_value,self.preserve_planning_support,
                side in self.grippers and side not in self.released_sides,bool(self.fault),self.hold_requested or self.teaching_busy() or self.teaching_rearm,side=side)
            self.planning_gripper_targets[side]=target
            result.successful=True;result.reason='Accepted by existing gripper impedance loop'
        except ValueError as exc:result.reason=str(exc)
        response.results=[result];return response
    def load_control_state(self):
        path=getattr(self.args,'state_file',None)
        if path:
            resume_path=Path(path).with_name('motor-hold-targets.json')
            if resume_path.exists():
                saved=json.loads(resume_path.read_text())
                if saved.get('side_schema')==SIDE_SCHEMA and saved.get('adapter_serials')==SERIALS:
                    self.resume_targets=saved.get('arms',{})
                    if (saved.get('gravity_compensation') and self.resume_targets
                            and not getattr(self.args,'gravity_compensation',False)
                            and getattr(self.args,'command',None) not in ('torque-off','reset-errors','startup-reset')):
                        raise RuntimeError('Retained HOLD uses gravity feedforward: restart with --gravity-compensation and its publisher; do not reuse as constant torque')
        if not path or not Path(path).exists():return
        state=json.loads(Path(path).read_text())
        if state.get('side_schema')!=SIDE_SCHEMA:
            raise RuntimeError('Stored motor state has incompatible arm names')
        self.released_sides=set(state['released_sides'])
        self.fault=state['fault'];self.side_errors=state['side_errors']
        self.first_fault_timing=state.get('first_fault_timing',{})
        self.recovery_saved=state.get('motor_recovery',{})
    def save_control_state(self):
        path=getattr(self.args,'state_file',None)
        if not path:return
        p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
        tmp=p.with_suffix('.tmp')
        tmp.write_text(json.dumps({'side_schema':SIDE_SCHEMA,'released_sides':sorted(self.released_sides),
            'fault':self.fault,'side_errors':self.side_errors,'first_fault_timing':self.first_fault_timing,
            'motor_recovery':self.recovery_saved,'timestamp':time.time()}))
        tmp.replace(p)
        self.save_hold_targets()
    def attach_resume(self,side):
        saved=self.resume_targets.get(side,{})
        gripper=checked_gripper_resume(saved,getattr(self.readers[side],'gripper_zero_native',0.),getattr(self.readers[side],'profile',None))
        if self.preserve_planning_support:
            gains=self.sessions[side].gains
            self.sessions[side].gains=((gains[0][0],10.),(gains[1][0],15.))+gains[2:]
        self.sessions[side].resume=saved.get('arm')
        self.grippers[side].resume=gripper

    def save_hold_targets(self):
        path=getattr(self.args,'state_file',None)
        if not path:return
        for side in SIDES:
            if side in self.released_sides or self.fault or self.teaching[side].engaged:
                self.resume_targets.pop(side,None)
                continue
            session=self.sessions.get(side);gripper=self.grippers.get(side)
            if not session or not gripper:continue
            q=self.raw.get(side)
            if (q is None or session.ack_target is None or gripper.ack_target is None
                    or session.isolated or gripper.isolated):
                self.resume_targets.pop(side,None)
                continue
            self.resume_targets[side]={
                'arm':{'target':list(session.ack_target),'measured':list(q[:6]),'feedforward':list(session.ack_feedforward)},
                'gripper':{'target':[gripper.ack_target],'measured':[q[6]],
                           'open_travel_rad':gripper.max_open,
                           'zero_native':getattr(self.readers[side],'gripper_zero_native',0.)}}
        p=Path(path).with_name('motor-hold-targets.json');p.parent.mkdir(parents=True,exist_ok=True)
        tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps({'side_schema':SIDE_SCHEMA,
            'adapter_serials':SERIALS,'gravity_compensation':self.gravity_enabled,'arms':self.resume_targets,'timestamp':time.time()}));tmp.replace(p)

    def request_exit(self):
        # Do not interrupt a CAN transaction inside a signal handler or issue
        # zero/disable commands. The motor keeps its last acknowledged MIT input.
        self.exit_requested=True
        self.recovery.cancel_requested=True
    def poll_gravity(self):
        if self.gravity_ipc is None:return
        # Arm workers can both finish their reads while the main tick is waiting.
        # Serialize the nonblocking socket and its sequence/pending dictionaries.
        with self.gravity_lock:
            sample=self.gravity_ipc.poll()
            if sample is not None:
                values,sampled=sample
                for index,side in enumerate(SIDES):self.gravity.update(side,values[index*6:index*6+6],sampled)
                self.gravity_diagnostic=dict(transport='local_datagram',source_age_ms=(time.monotonic()-sampled)*1000)
    def observe_gravity(self,side,q,acquired):
        if self.gravity_ipc is None:return
        with self.gravity_lock:
            names,values=positions_to_joints(side,q)
            self.gravity_observations[side]=(dict(zip(names,values)),acquired)
            if not all(s in self.gravity_observations for s in SIDES):return
            positions={k:v for s in SIDES for k,v in self.gravity_observations[s][0].items()}
            # Use the other arm's latest measured sample without a read barrier.
            # Its original age remains visible; never relabel cached data as new.
            sampled=min(self.gravity_observations[s][1] for s in SIDES)
            self.gravity_ipc.submit(positions,sampled)
    def gravity_ready(self):
        if not self.gravity_enabled:return True
        now=time.monotonic()
        with self.gravity_lock:
            return not self.gravity_rearm and all(side in self.gravity.starts and now-self.gravity.starts[side][0]>=self.gravity.duration
                and 0<=now-self.gravity.samples.get(side,([],float('-inf')))[1]<=.1 for side in SIDES)
    def update_gravity_control(self,side):
        # Poll at the point of use, after position I/O, rather than using only
        # the response that was available at the beginning of the control tick.
        with self.gravity_lock:
            self.poll_gravity();now=time.monotonic()
            stamp=self.gravity.samples.get(side,([],float('-inf')))[1]
            fresh=((self.gravity_ipc is not None or self.count_publishers('/hardware/gravity_feedforward')==1)
                and 0<=now-stamp<=.1)
            if fresh:
                obj=self.sessions[side]
                obj.feedforward=self.gravity.step(side,obj.feedforward,now)
                self.gravity_waiting.pop(side,None)
                if side not in self.gravity_rearm:return True
            elif side not in self.gravity_waiting:
                self.gravity_wait_count[side]+=1
                self.gravity_waiting[side]=dict(since=now,source_stamp=stamp if math.isfinite(stamp) else None)
        # Source availability is not a motor fault. Preserve the exact support
        # position/gains/FF and neutralize desired velocity on this very tick.
        # Cancel the old path so recovery cannot jump to its elapsed-time target.
        if not self.local_trajectory and (self.tracking[side] or self.lease.allowed[side]):
            self.gravity_rearm.add(side)
        self.sessions[side].velocity_target=[0.]*6
        self.tracking[side]=False;self.interpolators[side].clear()
        if side in self.local_buffers:self.local_buffers[side].cancel()
        return False
    def gravity_reference(self,msg):
        received=time.monotonic();source=msg.header.stamp.sec+msg.header.stamp.nanosec/1e9
        self.gravity_diagnostic=dict(received=received,source_age_ms=(self.get_clock().now().nanoseconds/1e9-source)*1000)
        try:
            stamp=source_monotonic_time(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9,
                self.get_clock().now().nanoseconds/1e9,time.monotonic(),.1)
            expected={f'{side}_joint{i}' for side in SIDES for i in range(1,7)}
            if set(msg.name)!=expected or len(msg.name)!=12 or len(msg.effort)!=12:raise ValueError('Incomplete gravity message')
            values=dict(zip(msg.name,msg.effort))
            torques={side:GravityBlend.valid([values[f'{side}_joint{i}'] for i in range(1,7)]) for side in SIDES}
            for side in SIDES:self.gravity.update(side,torques[side],stamp)
        except (ValueError,KeyError) as exc:
            self.gravity_diagnostic['rejected']=str(exc)
            self.gravity.samples.clear()
    def local_command(self,msg):
        side=identifier=None
        try:
            data=json.loads(msg.data);side=data['side'];identifier=data['id']
            if side not in SIDES or not isinstance(identifier,str) or not identifier:raise ValueError('Invalid trajectory identity')
            old=self.local_buffers.get(side)
            if data['op']=='cancel':
                self.local_seen.add(identifier)
                pending=self.local_pending.get(side)
                if pending is not None and pending[0]==identifier:
                    pending[1].cancel();self.local_pending.pop(side,None)
                if old is not None and old.id==identifier:old.cancel()
                return
            if data['op']!='load':raise ValueError('Invalid trajectory operation')
            if self.recovery_busy() and not self.recovery_home:raise ValueError('Recovery interlock active')
            if identifier in self.local_seen:return
            if side in self.local_pending:
                if self.local_pending[side][0]==identifier:return
                raise ValueError('Arm is validating a trajectory')
            if self.teaching_busy() or self.teaching_rearm or self.fault or self.hold_requested or side in self.released_sides or side not in self.sessions or not self.gravity_ready():
                raise ValueError('Motor owner not ready for trajectory')
            if old is not None and old.state in ('ready','running'):raise ValueError('Arm already has a trajectory')
            if not 0<=self.get_clock().now().nanoseconds/1e9-data['stamp']<=1.:raise ValueError('Expired trajectory transfer')
            names=[f'{side}_joint{i}' for i in range(1,7)]
            if len(data['names'])!=6 or set(data['names'])!=set(names):raise ValueError('Invalid trajectory joints')
            order=[data['names'].index(n) for n in names]
            points=[]
            for point in data['points']:
                row=dict(t=point['t'])
                for key in ('q','v','a'):
                    values=point.get(key,[])
                    if key=='a' and not values:continue
                    if len(values)!=6:raise ValueError('Incomplete trajectory point')
                    row[key]=[values[i] for i in order]
                points.append(row)
            self.local_pending[side]=(identifier,self.trajectory_pool.submit(Trajectory,points))
            self.local_errors.pop(side,None)
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            if side in SIDES:self.local_errors[side]=dict(id=identifier,state='rejected',error=str(exc))
    def accept_local(self):
        for side,(identifier,future) in list(self.local_pending.items()):
            if not future.done():continue
            self.local_pending.pop(side,None);self.local_seen.add(identifier)
            try:
                trajectory=future.result()
                if self.teaching_busy() or self.teaching_rearm or self.fault or self.hold_requested or side in self.released_sides:
                    raise ValueError('Owner entered HOLD while preparing trajectory')
                if any(abs(a-b)>1e-4 for a,b in zip(trajectory.points[0]['q'],self.sessions[side].target)):
                    raise ValueError('Trajectory start differs from retained target')
                self.local_buffers[side]=Playback(identifier,trajectory)
            except Exception as exc:
                self.local_errors[side]=dict(id=identifier,state='rejected',error=str(exc))
    def local_status(self):
        result={s:b.status() for s,b in self.local_buffers.items()}
        result.update({s:dict(id=v[0],state='loading') for s,v in self.local_pending.items()})
        result.update(self.local_errors)
        return result
    def local_arm(self,side,now):
        session=self.sessions[side];session.velocity_target=[0.]*6
        b=self.local_buffers.get(side)
        allowed=(not self.fault and not self.hold_requested and self.gravity_ready() and
            self.lease.ready_to_enable and self.lease.allowed[side] and
            0<=now-self.lease.status_time<=.5 and b is not None and self.local_ids.get(side)==b.id)
        if b is None:return session.target
        if not allowed:
            if b.state=='running':b.cancel()
            self.tracking[side]=False
            return session.target
        q,v=b.sample(now,session.target)
        if not recovery_step(session.target,q):
            b.cancel();raise ValueError('Local trajectory moves farther outside joint bounds')
        self.tracking[side]=b.state=='running';session.velocity_target=v
        return q
    def trajectory_reference(self,side,msg):
        if self.recovery_busy() and not self.recovery_home:return
        if self.teaching_busy() or self.teaching_rearm:return
        try:
            stamp=source_monotonic_time(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9,
                self.get_clock().now().nanoseconds/1e9,time.monotonic(),.1)
            names=[f'{side}_joint{i}' for i in range(1,7)]
            if len(msg.name)!=6 or set(msg.name)!=set(names) or len(msg.position)!=6 or len(msg.velocity)!=6:
                raise ValueError('Incomplete trajectory position/velocity pair')
            pairs=dict(zip(msg.name,zip(msg.position,msg.velocity)))
            q=[pairs[n][0] for n in names];v=[pairs[n][1] for n in names]
            if not all(math.isfinite(x) for x in q+v) or any(abs(x)>2.5 for x in v):
                raise ValueError('Invalid trajectory velocity')
            self.trajectory_samples[side]=(q,v,stamp)
        except (ValueError,KeyError):
            self.trajectory_samples.pop(side,None)
    def reference(self,msg):
        if self.recovery_busy() and not self.recovery_home:return
        if self.teaching_busy() or self.teaching_rearm:return
        if self.local_trajectory:return  # buffered path owns arm targets; no state relay
        try:
            if len(msg.name)!=len(msg.position) or len(set(msg.name))!=len(msg.name):raise ValueError('Invalid joint message')
            stamp=source_monotonic_time(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9,
                self.get_clock().now().nanoseconds/1e9,time.monotonic(),.1)
            v=dict(zip(msg.name,msg.position))
            q={s:[v[f'{s}_joint{i}'] for i in range(1,7)]+[v[f'{s}_gripper_joint1']] for s in SIDES}
            recovery={s:list(o.target) for s,o in self.sessions.items() if o.target is not None} if self.preserve_planning_support else None
            active={s for s in SIDES if self.lease.allowed[s]} if self.preserve_planning_support else None
            if self.trajectory_velocity:
                velocities={}
                for side in active:
                    positions,velocity,source_stamp=self.trajectory_samples[side]
                    if not 0<=time.monotonic()-source_stamp<=.1 or self.count_publishers(f'/planning/{side}_joint_targets')!=1:
                        raise ValueError('Stale or ambiguous trajectory source')
                    q[side][:6]=positions
                    velocities[side]=list(velocity)
                    stamp=min(stamp,source_stamp)
                self.reference_velocities=velocities
            self.lease.reference(q,stamp,recovery_from=recovery,active_sides=active);self.refs+=1
        except (ValueError,KeyError):
            self.lease.reference_time=float('-inf')
            for ramp in self.interpolators.values():ramp.clear()
    def vr_status(self,msg):
        self.normal_release={s:False for s in SIDES}
        try:
            v=json.loads(msg.data)
            if v.get('backend')!='mock':raise ValueError('Unexpected controller graph')
            if v.get('side_schema')!=SIDE_SCHEMA:raise ValueError('Controller side names do not match motor owner')
            if not self.recovery_busy() and v.get('recovery_attempt_id'):
                self.lease.status('HOLD',{s:False for s in SIDES},time.monotonic())
                self.lease.reference_time=float('-inf')
                return
            if not self.recovery_busy() and self.recovery_rearm:
                if v['mode']=='HOLD' or not any(v['allowed'].get(s) is True for s in SIDES):
                    self.recovery_rearm=False
                    self.lease.status('HOLD',{s:False for s in SIDES},time.monotonic())
                return
            if self.recovery_busy() and (not self.recovery_home or not self.recovery_authorized({'HOMING'}) or
                    v.get('recovery_attempt_id')!=self.recovery.status()['attempt_id']):
                self.lease.status('HOLD',{s:False for s in SIDES},time.monotonic())
                self.lease.reference_time=float('-inf')
                return
            if self.teaching_busy():return
            # A live stream has no cancelable buffer. Wait for its producer to
            # acknowledge idle; fresh gravity alone must not revive old Execute.
            for side in tuple(self.gravity_rearm):
                if v['mode']=='HOLD' or v['allowed'].get(side) is False:self.gravity_rearm.discard(side)
            if self.teaching_rearm:
                if v['mode']=='HOLD' or not any(v['allowed'].get(s) is True for s in SIDES):
                    self.teaching_rearm=False
                    self.lease.status('HOLD',{s:False for s in SIDES},time.monotonic())
                return
            if self.lease.mode=='HOLD' and v['mode']=='TELEOP' and not self.fault:self.hold_requested=False
            self.lease.status(v['mode'],v['allowed'],time.monotonic())
            self.local_ids=v.get('trajectory_ids',{})
            self.normal_release={s:(v['mode']=='TELEOP' and
                v.get('grips',{}).get(s) is False and
                v.get('blocked',{}).get(s) is False and
                v['allowed'].get(s) is False) for s in SIDES}
            for s in SIDES:
                if v['mode']!='TELEOP' or not self.lease.allowed[s]:self.interpolators[s].clear()
            if self.preserve_planning_support and self.input_source=='direct':
                events=v.get('planning_cancel_ids',{})
                if not isinstance(events,dict):raise ValueError('Invalid planning cancellation')
                for s in SIDES:
                    identifier=events.get(s)
                    if not isinstance(identifier,str) or not identifier or self.planning_cancel_seen.get(s)==identifier:continue
                    self.planning_cancel_seen[s]=identifier
                    if (v['mode']=='TELEOP' and not self.lease.allowed[s] and self.tracking[s]
                            and not self.fault and not self.hold_requested):
                        self.planning_cancel_pending.add(s)
        except (ValueError,KeyError):
            self.planning_cancel_pending.clear()
            self.lease.status_time=float('-inf')
            for ramp in self.interpolators.values():ramp.clear()
    def start_motors(self):
        # The existing X transition enables at measured pose; no startup homing.
        for ramp in self.interpolators.values():ramp.clear()
        for s in SIDES:
            self.sessions[s]=HoldSession(self.readers[s],self.status_readers[s])
            self.grippers[s]=GripperSession(self.readers[s],self.status_readers[s],self.gripper_control)
            self.attach_resume(s)
        def start(s):self.sessions[s].start();self.grippers[s].start()
        jobs=[self.pool.submit(start,s) for s in SIDES];wait(jobs)
        for job in jobs:job.result()
        self.last=time.monotonic()
        self.get_logger().info('Both real arms enabled at measured position; following original VR outputs')
    def hold(self,request,response,cancel_recovery=True):
        if cancel_recovery and self.recovery_busy():
            self.recovery_home=False;self.recovery.cancel()
        if self.teaching_session:self.teaching_restore_hold=True
        for mode in self.teaching.values():mode.request_stop('HOLD or fault')
        self.planning_cancel_pending.clear()
        for buffer in self.local_buffers.values():buffer.cancel()
        for identifier,future in self.local_pending.values():self.local_seen.add(identifier);future.cancel()
        self.local_pending.clear()
        self.hold_requested=True
        for ramp in self.interpolators.values():ramp.clear()
        # Repeated HOLD (including post-enable pose synchronization) must not
        # erase the target-position error supporting the load. Capture measured
        # pose only on the transition out of active tracking, once.
        for side,obj in self.sessions.items():
            if self.tracking[side] and not self.preserve_planning_support:obj.stop()
            self.tracking[side]=False
        for obj in self.grippers.values():
            if obj.tracking:obj.stop()
        response.success=True;response.message='HOLD requested; motor control stays alive; no torque release'
        return response
    def manual_torque(self,side,request,response):
        """Explicit service only. Serialized with tick by the single-threaded executor."""
        response.success=False
        if self.recovery_busy():response.message='Recovery interlock active';return response
        if not self.args.drive:
            response.message='Read-only owner: torque commands unavailable';return response
        if side not in (*SIDES,'both'):
            response.message='Unknown arm';return response
        if request.data and self.teaching_busy():
            response.message='End teaching before torque ON';return response
        if request.data and self.fault:
            response.message='Fault latched; no enable or automatic fault clearing: '+self.fault;return response
        if request.data and self.feedback_errors:
            response.message='Position feedback unavailable; no enable requested: '+str(self.feedback_errors);return response
        selected=SIDES if side=='both' else (side,)
        if request.data:
            # Reject incompatible coordinates before touching either session.
            # A rejected service request must not terminate the running owner.
            try:
                for s in selected:
                    if s not in self.sessions or s in self.released_sides:
                        checked_gripper_resume(self.resume_targets.get(s,{}),
                            getattr(self.readers[s],'gripper_zero_native',0.),getattr(self.readers[s],'profile',None))
            except RuntimeError as exc:
                response.message=str(exc);return response
        self.hold(None,Trigger.Response())
        # Manual release must never be undone by an automatic X/start transition.
        self.manual_enable=True
        errors=[]
        for s in selected:
            self.planning_gripper_targets.pop(s,None)
            if request.data:
                if s in self.sessions and s not in self.released_sides:continue
                # Explicit OFF -> ON creates a new arm session. The serialized
                # mode queries pause ROS callbacks, so wait for its first fresh
                # gravity sample instead of reusing the previous blend's clock.
                # Already-running arms keep their staleness guard and support.
                self.gravity.starts.pop(s,None)
                self.gravity.samples.pop(s,None)
                self.sessions[s]=HoldSession(self.readers[s],self.status_readers[s])
                self.grippers[s]=GripperSession(self.readers[s],self.status_readers[s],self.gripper_control)
                self.attach_resume(s)
                self.released_sides.discard(s)
                try:
                    self.sessions[s].start();self.grippers[s].start()
                    # ON can be a one-shot command with no following tick.
                    # Keep its already-read, acknowledged HOLD for handover.
                    self.raw[s]=list(self.grippers[s].last_measured)
                except Exception as exc:
                    self.grippers[s].isolated=True
                    errors.append(f'{s}: {exc}');self.record_fault(exc,s)
                    break  # Do not enable additional arms after a partial failure.
            else:
                # Inhibit all future setpoints BEFORE sending the explicit disables.
                self.released_sides.add(s)
                if self.teaching[s].engaged:
                    self.sessions[s].gains=self.teaching[s].original
                    self.teaching[s]=TeachingControl()
                for mid,motor in enumerate(self.readers[s].motors,1):
                    try:
                        stamp=time.time();motor.disable()
                        self.status_readers[s]([mid],stamp,0)
                    except Exception as exc:errors.append(f'{s} motor {mid}: {exc}')
        if errors:self.record_fault(RuntimeError('; '.join(errors)),'manual_torque')
        self.last=time.monotonic()
        self.save_control_state()
        response.success=not errors
        response.message=('; '.join(errors) if errors else
            f'{side}: '+('enabled in measured-position HOLD' if request.data else 'torque OFF confirmed'))
        return response
    def startup_reset(self):
        """Reset once only after fresh reports confirm all 14 motors stopped."""
        if self.sessions or not self.args.drive:
            raise RuntimeError('Startup reset requires an idle writable owner')
        modes={}
        for side in SIDES:
            status=self.status_readers[side]
            modes[side]=read_running_modes(list(enumerate(self.readers[side].motors,1)),
                lambda ids,stamp,mode,status=status:status(ids,stamp,mode,allow_fault=True))
        if any(mode!=0 for arm in modes.values() for mode in arm.values()):
            return 'Startup reset skipped: motor torque is ON/HOLD; no disable or clear command sent'
        response=self.reset_errors('both',Trigger.Request(),Trigger.Response())
        if not response.success:raise RuntimeError(response.message)
        return 'Startup reset: '+response.message

    def reset_errors(self,side,request,response):
        """Explicit recovery only after fresh hardware reports confirm torque OFF."""
        response.success=False
        if self.recovery_busy():response.message='Recovery interlock active';return response
        selected=SIDES if side=='both' else (side,)
        if not self.args.drive or side not in (*SIDES,'both'):
            response.message='Requires a writable owner and an explicit arm';return response
        try:
            # Inspect actual mode without DISABLE; saved OFF flags are not proof.
            # Finish ALL selected motors' preflight before sending any clear.
            for s in selected:
                status=self.status_readers[s]
                modes=read_running_modes(list(enumerate(self.readers[s].motors,1)),
                    lambda ids,stamp,mode,status=status:status(ids,stamp,mode,allow_fault=True))
                if any(mode!=0 for mode in modes.values()):
                    response.message=f'{s}: motor torque is ON/HOLD; reset requires actual torque OFF'
                    return response
            self.hold(None,Trigger.Response());self.manual_enable=True
            self.released_sides.update(selected)
            for s in selected:
                for mid,motor in enumerate(self.readers[s].motors,1):
                    stamp=time.time();motor.clear_error()
                    self.status_readers[s]([mid],stamp,0)
            # A single-arm reset must not erase unrelated controller faults.
            if side=='both':
                self.recovery.incident=None
                self.recovery.state.update(phase='IDLE',message='',busy=False,homing_allowed=False)
                self.recovery_saved=self.recovery.persistent()
                self.fault='';self.side_errors.clear()
                self.first_fault_timing.clear()
                self.sessions.clear();self.grippers.clear();self.planning_gripper_targets.clear()
                self.tracking={s:False for s in SIDES}
                # Confirmed stopped motors begin a new control session. Old
                # gravity blend/sample timestamps must not survive reset and
                # turn the serialized enable queries into a stale-source fault.
                self.gravity=GravityBlend(self.gravity.duration)
                self.gravity_waiting.clear();self.gravity_observations.clear();self.gravity_rearm.clear()
            response.success=True
            response.message=f'{side}: fresh stopped/fault-free responses confirmed; torque stays OFF'
            if side!='both':response.message+='; controller latch retained (both-arm reset clears it)'
        except Exception as exc:
            self.record_fault(exc,'manual_reset');response.message=str(exc)
        finally:
            self.last=time.monotonic()
            self.save_control_state()
        return response
    def record_fault(self,exc,side='control'):
        first=not self.fault
        changed=self.side_errors.get(side)!=str(exc)
        self.side_errors[side]=str(exc)
        if isinstance(exc,MotorFault):self.recovery.note_fault(side,exc.motor_id,exc.flags)
        elif self.recovery.incident is not None:
            self.recovery.incident['blocked_reason']='Additional controller or communication fault: '+str(exc)
            if self.recovery_busy():self.recovery.fail(str(exc));self.recovery_home=False
            self.persist_recovery(self.recovery.persistent())
        if side not in self.first_fault_timing:
            self.first_fault_timing[side]=dict(timestamp=time.time(),error=str(exc),
                loop=copy.deepcopy(self.loop_timing),arm=copy.deepcopy(self.arm_timing.get(side,{})),
                telemetry=self.telemetry.snapshot())
        if first:
            self.fault=f'{side}: {exc}'
            self.recovery_home=False
            self.hold(None,Trigger.Response(),cancel_recovery=False)
            self.get_logger().error(self.fault+'; new motion blocked, healthy motors remain in HOLD')
        if first or changed:self.save_control_state()
    def tick(self):
        if self.exit_requested:return
        self.check_recovery_lease()
        self.poll_gravity()
        if self.local_trajectory:self.accept_local()
        start=time.monotonic();dt=start-self.last;self.last=start;stamp=self.get_clock().now().to_msg();jobs=[]
        previous_max=self.loop_timing.get('max_gap_ms',0.)
        self.loop_timing=dict(gap_ms=dt*1000,max_gap_ms=max(previous_max,dt*1000))
        if dt>.1:
            # Restart interpolation from the retained command after the paused
            # tick; never catch up an old segment across a scheduler stall.
            for ramp in self.interpolators.values():ramp.clear()
        try:
            self.raw={};observations={};read_errors={}
            def send(s):
                acquired=time.monotonic();source_stamp=self.get_clock().now().to_msg()
                arm_dt=acquired-self.arm_last[s];self.arm_last[s]=acquired
                timing=dict(phase='position_read',dispatch_ms=(acquired-start)*1000)
                self.arm_timing[s]=timing
                try:q=self.readers[s].read()
                except Exception as exc:
                    timing['read_ms']=(time.monotonic()-acquired)*1000
                    read_errors[s]=exc;raise
                timing['read_ms']=(time.monotonic()-acquired)*1000
                observations[s]=(q,source_stamp,acquired)
                self.raw[s]=q
                self.observe_gravity(s,q,acquired)
                if s not in self.sessions or s in self.released_sides:
                    timing['phase']='read_complete';return
                timing['phase']='arm_control'
                def arm(measured,acquired,now):
                    if self.gravity_enabled and not self.fault:
                        if not self.update_gravity_control(s):
                            if self.teaching[s].engaged:
                                self.teaching[s].request_stop('gravity source unavailable')
                                return self.teaching[s].step(self.sessions[s],measured[:6],now)
                            return self.sessions[s].target
                    if self.teaching[s].engaged:
                        return self.teaching[s].step(self.sessions[s],measured[:6],now)
                    if s in self.planning_cancel_pending:
                        self.planning_cancel_pending.discard(s)
                        if (not self.fault and not self.hold_requested and not self.lease.allowed[s]
                                and 0<=now-self.lease.status_time<=.5):
                            # HoldSession validates this tick's feedback before
                            # invoking us. Rebase once, retaining gains and FF.
                            self.tracking[s]=False;self.interpolators[s].clear()
                            self.sessions[s].velocity_target=[0.]*6
                            if s in self.local_buffers:self.local_buffers[s].cancel()
                            return measured[:6]
                    if self.local_trajectory:return self.local_arm(s,time.monotonic())
                    previous_velocity=list(self.sessions[s].velocity_target)
                    self.sessions[s].velocity_target=[0.]*6
                    goal=None if self.teaching_rearm or self.fault or self.hold_requested or not self.gravity_ready() else self.lease.goal(s,now)
                    if self.trajectory_velocity and goal is not None:
                        sample=self.trajectory_samples.get(s)
                        if sample is None or not 0<=now-sample[2]<=.1 or self.count_publishers(f'/planning/{s}_joint_targets')!=1:
                            goal=None
                    if goal is not None:
                        if self.preserve_planning_support and not self.tracking[s]:
                            # First Execute tick must be the exact existing HOLD
                            # command. Do not jump position and invent a cancelling
                            # feedforward term. Subsequent ticks use the selected
                            # interpolation from that last commanded position.
                            held=list(self.sessions[s].target)
                            self.tracking[s]=True
                            self.interpolators[s].retarget(held+[0.]*6 if self.trajectory_velocity else held,
                                list(goal[:6])+self.reference_velocities[s] if self.trajectory_velocity else goal[:6],now)
                            return held
                        self.tracking[s]=True
                        if self.interpolation.mode=='none':
                            if self.preserve_planning_support and not recovery_step(self.sessions[s].target,goal[:6]):
                                raise ValueError('Planning command moves farther outside joint limit')
                            if self.trajectory_velocity:self.sessions[s].velocity_target=list(self.reference_velocities[s])
                            return goal[:6]
                        ramp=self.interpolators[s]
                        if self.trajectory_velocity:
                            pair=ramp.advance(self.sessions[s].target+previous_velocity,list(goal[:6])+self.reference_velocities[s],now)
                            candidate=pair[:6];velocity=pair[6:]
                        else:candidate=ramp.advance(self.sessions[s].target,goal[:6],now)
                        if self.preserve_planning_support and not recovery_step(self.sessions[s].target,candidate):
                            raise ValueError(f'Interpolated command moves farther outside joint limit: side={s}, previous={self.sessions[s].target}, candidate={list(candidate)}, goal={list(goal[:6])}, ramp_start={ramp.start}, ramp_goal={ramp.goal}')
                        if self.trajectory_velocity:self.sessions[s].velocity_target=list(velocity)
                        return candidate
                    self.interpolators[s].clear()
                    if self.tracking[s]:
                        self.tracking[s]=False
                        if (not self.fault and not self.hold_requested and self.normal_release[s]
                                and self.lease.ready_to_enable
                                and 0<=now-self.lease.status_time<=.5
                                and 0<=now-self.lease.reference_time<=.1):
                            # Keep the position error supporting the arm's load.
                            # Normal clutch release must not rebase at a sagged
                            # measured pose. Faults/expiry retain measured HOLD.
                            return self.sessions[s].target
                        return self.sessions[s].target if self.preserve_planning_support else measured[:6]
                    return self.sessions[s].target
                def finger(now):
                    if s in self.gravity_waiting or s in self.gravity_rearm:
                        # Preserve the already supported opening, including signed
                        # encoder endpoints. It is not a new bounded command and
                        # must not be recaptured from a drifting measured position.
                        self.grippers[s].tracking=False
                        return None
                    if self.teaching_busy() or self.teaching_rearm:return None
                    if self.preserve_planning_support and s in self.planning_gripper_targets and not self.fault and not self.hold_requested:
                        return self.planning_gripper_targets[s]
                    if self.local_trajectory:return None  # arm planning does not command grippers
                    goal=None if self.fault or self.hold_requested else self.lease.goal(s,now)
                    return None if goal is None else goal[6]
                def arm_step():
                    try:
                        self.sessions[s].tick(arm_dt,arm,feedback=(q,acquired))
                    except Exception:
                        if self.teaching[s].engaged:
                            self.sessions[s].restore_sent_control()
                            self.teaching[s].transmission_failed()
                        raise
                    self.teaching[s].acknowledge()
                    timing['phase']='gripper_control'
                try:self.grippers[s].tick_with_arm(q[6],acquired,finger,arm_step,self.readers[s].pool)
                finally:timing['control_ms']=(time.monotonic()-acquired)*1000-timing['read_ms']
                timing['phase']='complete'
            # Each arm reads and sends without the other arm's position barrier.
            # Join before ROS/lifecycle callbacks, preserving their serialization.
            sides=tuple(SIDES)
            jobs=[self.pool.submit(send,s) for s in sides];wait(jobs)
            self.raw={s:sample[0] for s,sample in observations.items()}
            self.frames+=1
            self.loop_timing['read_ms']=max((v.get('read_ms',0.) for v in self.arm_timing.values()),default=0.)
            new_read_errors=set(read_errors)-self.feedback_errors.keys()
            for s in sides:
                if s in observations:self.feedback_errors.pop(s,None)
                elif s in read_errors:self.feedback_errors[s]=str(read_errors[s])
            for side,job in zip(sides,jobs):
                try:job.result()
                except Exception as exc:
                    if side not in read_errors or set(self.sessions)-self.released_sides:
                        self.record_fault(exc,side)
                    elif side in new_read_errors:
                        self.get_logger().warning(f'{side}: idle position read failed: {exc}')
                    continue
                if side not in self.grippers or side in self.released_sides:continue
                try:
                    contact=self.grippers[side].contact_event
                    self.grippers[side].contact_event=None
                    if contact is not None and not self.fault and not self.hold_requested:
                        contact_msg=String(data=json.dumps(dict(type='gripper_contact',side=side,stamp=contact)))
                        self.telemetry.submit('contact_'+side,lambda msg=contact_msg:self.contact_pub.publish(msg))
                except Exception as exc:
                    self.get_logger().warning(f'Contact notification failed: {exc}')
            self.finish_teaching_transition()
            self.advance_recovery(observations)
            if observations:
                # Use the oldest included request-start stamp. Never timestamp
                # delayed feedback as new merely because publishing is asynchronous.
                observed=JointState();observed.header.stamp=min(observations.values(),key=lambda x:x[2])[1]
                for side,(q,_,_) in observations.items():
                    names,values=positions_to_joints(side,q);observed.name.extend(names);observed.position.extend(values)
                self.telemetry.submit('states',lambda msg=observed:self.states.publish(msg))
            if not self.sessions:
                if (self.args.drive and not self.manual_enable and not self.fault and not self.hold_requested and len(self.raw)==2 and self.lease.ready_to_enable and
                    0<=start-self.lease.status_time<=.5 and 0<=start-self.lease.reference_time<=.1 and
                    self.count_publishers(self.reference_topic)==1):self.start_motors()
                return
            msg=JointState();msg.header.stamp=stamp
            for s in self.sessions:
                if s in self.released_sides:continue
                msg.name.extend([f'{s}_joint{i}' for i in range(1,7)]+[f'{s}_gripper_motor'])
                msg.velocity.extend(list(self.sessions[s].ack_velocity)+[0.])
                msg.position.extend(list(self.sessions[s].target or self.raw.get(s,[0.]*6)[:6])+[self.grippers[s].target or 0.])
            self.telemetry.submit('commands',lambda msg=msg:self.commands.publish(msg))
        except Exception as exc:
            for job in jobs:
                try:job.result()
                except Exception:pass
            self.record_fault(exc)
        finally:
            self.loop_timing['work_ms']=(time.monotonic()-start)*1000
    def report(self):
        reference_age_ms=(time.monotonic()-self.lease.reference_time)*1000
        # Startup/teaching invalidate the reference; strict JSON clients reject Infinity.
        if not math.isfinite(reference_age_ms):reference_age_ms=None
        v={'path':'Quest -> original IK/JTC -> '+('LeRobot -> ' if self.input_source=='lerobot' else '')+'RS motors',
           'lifecycle':'session_v1','controller_running':not self.exit_requested,'pid':os.getpid(),
           'local_trajectory':self.local_trajectory,'local_trajectories':self.local_status(),
           'trajectory_velocity':self.trajectory_velocity,'commanded_velocity':{s:o.ack_velocity for s,o in self.sessions.items()},
           'teaching':{s:mode.status() for s,mode in self.teaching.items()},'teaching_rearm':self.teaching_rearm,
           'input_source':self.input_source,'reference_topic':self.reference_topic,
           'gripper_control':{'damping':self.gripper_control.damping,
               'moving_torque_limit':self.gripper_control.moving_torque_limit,
               'holding_torque_limit':self.gripper_control.holding_torque_limit},
           'command_interpolation':self.interpolation.mode,
           'command_interpolation_duration_s':self.interpolation.duration_s,
           'side_schema':SIDE_SCHEMA,'adapter_serials':SERIALS,
           'gripper_coordinates':{s:{'zero_native_rad':getattr(r,'gripper_zero_native',0.),
               'open_travel_rad':r.profile[1] if getattr(r,'profile',None) else None,
               'native_rad':getattr(r,'native_gripper_position',None)} for s,r in self.readers.items()},
           'gravity_compensation':self.gravity_enabled,'gravity_ready':self.gravity_ready(),'planning_support':self.preserve_planning_support,'support_torque':{s:o.feedforward for s,o in self.sessions.items()},'enabled':bool(set(self.sessions)-self.released_sides),'released_sides':sorted(self.released_sides),'manual_enable':self.manual_enable,'fault':self.fault,'hold_requested':self.hold_requested,'side_errors':self.side_errors,'feedback_errors':self.feedback_errors,'isolated_motors':{s:sorted(obj.isolated) for s,obj in self.sessions.items()},'raw':self.raw,'tracking':self.tracking,
           'vr_mode':self.lease.mode,'vr_allowed':self.lease.allowed,'references':self.refs,'feedback_frames':self.frames,
           'reference_age_ms':reference_age_ms,'timestamp':time.time()}
        # Latest samples at report time. Some control modes bypass the reference
        # lease. A successful per-motor send records submission, even in a partial batch.
        v['last_accepted_reference_rad'] = {
            side: values[:6] for side, values in self.lease.values.items()
        } if reference_age_ms is not None else {}
        v['last_submitted_arm_rad'] = {
            side: [cmd[0] if cmd is not None else None for cmd in session.sent_control]
            for side, session in self.sessions.items()
        }
        v['control_timing']={**self.loop_timing,'arms':{
            side:{**session.timing,'late_callbacks':session.late_callbacks}
            for side,session in self.sessions.items()}}
        v['control_timing']['phases']=copy.deepcopy(self.arm_timing)
        v['gripper_ack_retries'] = {
            side: {'sent': gripper.ack_retries, 'recovered': gripper.ack_retries_recovered}
            for side, gripper in self.grippers.items()
        }
        v['gripper_feedback_refreshes'] = {
            side: {'attempted': gripper.feedback_refreshes,
                   'recovered': gripper.feedback_refreshes_recovered}
            for side, gripper in self.grippers.items()
        }
        v['first_fault_timing']=copy.deepcopy(self.first_fault_timing)
        v['startup_reset_result']=self.startup_reset_result
        v['motor_fault_incident']=copy.deepcopy(self.recovery.incident)
        v['recovery']=self.recovery.status()
        v['recovery_rearm']=self.recovery_rearm
        v['telemetry']=self.telemetry.snapshot()
        if self.telemetry_process:v['telemetry_process']=self.telemetry_process.snapshot()
        v['gravity_transport']='local_datagram' if self.gravity_ipc else 'ROS'
        v['gravity_waiting']=dict(self.gravity_waiting)
        v['gravity_rearm']=sorted(self.gravity_rearm)
        v['gravity_wait_count']=dict(self.gravity_wait_count)
        v['gravity_diagnostic']=dict(self.gravity_diagnostic)
        payload=json.dumps(v)
        if self.exit_requested:
            self.write_status(payload)
        else:self.telemetry.submit('status',lambda:self.deliver_status(payload))
    def write_status(self,payload):
        if self.args.status_file:
            p=Path(self.args.status_file);tmp=p.with_suffix('.tmp');tmp.write_text(payload);tmp.replace(p)
            now=time.monotonic()
            if self.exit_requested or now-getattr(self,'_turn_reference_written',0.)>=2.:
                self._turn_reference_written=now
                try:save_turn_reference(p,json.loads(payload))
                except OSError as exc:self.get_logger().warning(f'Unable to persist gripper turn reference: {exc}')
    def deliver_status(self,payload):
        self.write_status(payload)
        self.status_pub.publish(String(data=payload))
    def close(self):
        self.pool.shutdown(wait=True)
        if self.recovery_busy():self.recovery_cancel(None,Trigger.Response())
        for side,session in self.sessions.items():
            if side not in self.released_sides:
                try:
                    if self.teaching[side].engaged:
                        acquired=time.monotonic();q=self.readers[side].read()
                        if not 0<=time.monotonic()-acquired<=.1:raise ValueError('Stale feedback on teaching shutdown')
                        self.teaching[side].finish(session,q[:6])
                        session.tick(0.,feedback=(q,acquired))
                        self.teaching[side].acknowledge()
                        self.raw[side]=q
                    session.hold_velocity()
                except Exception as exc:
                    if self.teaching[side].engaged:
                        self.teaching[side].transmission_failed()
                        session.restore_sent_control()
                    self.get_logger().error(f'{side}: failed to restore HOLD while retaining torque: {exc}')
        if self.trajectory_pool is not None:self.trajectory_pool.shutdown(wait=True,cancel_futures=True)
        self.save_hold_targets()
        # Transport teardown is not a motor stop. No disable/zero/clear command.
        for r in self.status_readers.values():r.close()
        for r in self.readers.values():r.close()
        # Neutralize moving feedforward and close CAN before any telemetry wait.
        # Do not destroy publishers or write final status while an old callback
        # can still publish/write. Keep the owner alive if DDS has not returned.
        if not self.telemetry.close():
            self.get_logger().warning('CAN closed with torque retained; waiting for in-flight telemetry before final shutdown')
            self.telemetry.close(timeout=None)
        if self.telemetry_process:self.telemetry_process.close()
        if self.gravity_ipc:self.gravity_ipc.close()
        try:
            # All readers/telemetry are drained. This also covers short OFF,
            # reset, failed startup and standalone ON paths without extra CAN I/O.
            save_turn_samples(turn_reference_status_path(self.args),SERIALS,
                {side:sample for side,reader in self.readers.items()
                 if (sample:=getattr(reader,'turn_sample',None)) is not None})
        except OSError as exc:self.get_logger().warning(f'Unable to persist gripper turn reference: {exc}')

def one_shot(args):
    n=MotorSink(args)
    try:
        if args.command=='startup-reset':
            print(n.startup_reset(),flush=True)
            return
        if args.command=='reset-errors':
            response=n.reset_errors(args.arm,Trigger.Request(),Trigger.Response())
        else:
            response=n.manual_torque(args.arm,SetBool.Request(data=args.command=='torque-on'),SetBool.Response())
        if not response.success:raise RuntimeError(response.message)
    finally:
        n.close();n.destroy_node()
    print(response.message+'; CAN connection closed after this command',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--drive',action='store_true');p.add_argument('--status-file');p.add_argument('--manual-enable',action='store_true',help='Only explicit torque on services enable motors');p.add_argument('--input-source',choices=('direct','lerobot'),default='direct')
    runtime=_rebot_paths.state_root
    p.add_argument('--state-file',default=str(runtime/'motor-control-state.json'))
    p.add_argument('--can-lock',default=str(runtime/'can-owner.lock'))
    p.add_argument('--session-lock')
    p.add_argument('--startup-reset-if-off',action='store_true',
        help='Before normal loop, run the existing startup reset only when every motor reports torque OFF')
    GripperControlConfig.add_arguments(p)
    p.add_argument('--gripper-zero-file',type=Path,
        default=Path(__file__).resolve().parents[1]/'config/gripper-zero.json',
        help='Serial-bound closed native encoder references; software offsets only')
    p.add_argument('--local-trajectory',action='store_true',help='MoveIt only: buffer complete trajectory and sample q/v on motor output clock')
    p.add_argument('--trajectory-velocity',action='store_true',help='MoveIt only: use paired JTC reference position/velocity for MIT')
    p.add_argument('--gravity-compensation',action='store_true',help='Apply fresh measured-pose Pinocchio gravity with 0.5s blend; never release torque on source loss')
    p.add_argument('--gravity-ipc-address',help='Physical planning: local gravity worker address, independent of display DDS')
    p.add_argument('--isolated-telemetry',action='store_true',help='Publish display/status data in a separate process; no CAN ownership in child')
    p.add_argument('--preserve-planning-support',action='store_true',help='MoveIt only: preserve MIT support torque across Execute transitions')
    p.add_argument('--command-interpolation',choices=('none','linear','quadratic'),default='none')
    p.add_argument('--command-interpolation-duration-s',type=float,default=1/30)
    p.add_argument('--command',choices=('torque-on','torque-off','reset-errors','startup-reset'))
    p.add_argument('--arm',choices=('left','right','both'))
    args=p.parse_args()
    if bool(args.command)!=bool(args.arm):p.error('--command and --arm must be supplied together')
    assert os.environ.get('ROS_DOMAIN_ID')=='73'
    n=None;stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
        if n is not None:n.request_exit()
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        with can_ownership(args.can_lock):
            if args.command:
                one_shot(args);return
            if args.session_lock and not session_running(args.session_lock):
                raise RuntimeError('No active LeRobot session; no persistent motor process started')
            n=MotorSink(args)
            try:
                if args.startup_reset_if_off:
                    try:
                        n.startup_reset_result=n.startup_reset()
                        print(n.startup_reset_result,flush=True)
                    except Exception as exc:
                        n.record_fault(exc,'startup_reset')
                        raise
                while not stopping and not n.exit_requested and rclpy.ok():
                    if args.session_lock and not session_running(args.session_lock):break
                    rclpy.spin_once(n,timeout_sec=.1)
            finally:
                n.request_exit()
                n.close()
                try:n.report()
                finally:n.destroy_node()
    finally:
        if rclpy.ok():rclpy.shutdown()
if __name__=='__main__':main()
