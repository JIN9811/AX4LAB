"""One-arm current-position hold, using pinned Seeed RS MIT arm gains.

No VR input, home movement, gripper commands, zero writes or persistent writes.
"""
import math
import time
from .joint_limits import ARM_POSITION_BOUNDS

GAINS=((50.,3.),(150.,10.),(150.,10.),(50.,5.),(50.,4.),(50.,4.))
BOUNDS=ARM_POSITION_BOUNDS

class MotorFault(RuntimeError):
    def __init__(self,motor_id,flags):
        self.motor_id=motor_id;self.flags=flags
        super().__init__(f'motor {motor_id} fault {flags}')

def resume_target(snapshot, measured):
    if not isinstance(snapshot,dict):
        raise RuntimeError('Running motor requires a confirmed previous HOLD target; no new command sent')
    target=snapshot.get('target',[]);previous=snapshot.get('measured',[])
    if len(target)!=len(measured) or len(previous)!=len(measured) or not all(
            math.isfinite(v) for v in [*target,*previous,*measured]):
        raise RuntimeError('Invalid previous HOLD target; no new command sent')
    if any(abs(a-b)>.01 for a,b in zip(measured,previous)):
        raise RuntimeError('Pose moved since previous HOLD; no replacement target sent')
    return list(target)

def read_running_modes(motors, status):
    """Get fresh type-2 run states without MIT, enable, disable or reset.

    RobStride has no single-shot feedback query. Temporarily request active
    reports, then turn reporting off again to avoid continuous CAN traffic.
    This changes telemetry only, never the motor control mode or torque.
    """
    modes = {}
    for mid, motor in motors:
        since = time.time()
        try:
            motor.robstride_set_active_report(True)
            reply = status([mid], since, None)
            if not isinstance(reply, dict) or reply.get(mid) not in (0, 2):
                raise RuntimeError(f'Motor {mid}: fresh stopped/running state unavailable')
            modes[mid] = reply[mid]
        finally:
            motor.robstride_set_active_report(False)
    return modes


class HoldSession:
    def __init__(self,reader,fresh_status):
        self.gains=GAINS
        self.reader=reader;self.fresh_status=fresh_status;self.target=None;self.touched=[]
        self.isolated=set();self.hold_pending=False
        self.resume=None;self.ack_target=None
        self.feedforward=[0.]*6;self.ack_feedforward=[0.]*6
        self.velocity_target=[0.]*6;self.ack_velocity=[0.]*6
        self.timing={};self.late_callbacks=0
        self.sent_control=[None]*6

    @staticmethod
    def validate_support(values):
        if len(values)!=6 or any(not math.isfinite(v) or abs(v)>limit
                for v,limit in zip(values,(36.,36.,36.,14.,14.,14.))):
            raise RuntimeError('Invalid planning support torque')
        return list(values)

    def check_status(self,ids,stamp,mode):
        try:self.fresh_status(ids,stamp,mode)
        except MotorFault as exc:
            self.isolated.add(exc.motor_id)
            # Freeze the supporting command for healthy joints. Rebasing at
            # measured positions erases their load-supporting position error.
            self.velocity_target=[0.]*6
            self.hold_pending=False
            raise

    def start(self,*,measured_support=None):
        if self.touched:raise RuntimeError('Session already started')
        for motor in self.reader.motors[:6]:
            if motor.robstride_get_param_i8(0x7005,100)!=0:raise RuntimeError('Existing mode must be native MIT')
        modes=read_running_modes(list(enumerate(self.reader.motors[:6],1)),self.fresh_status)
        self.target=self.reader.read()[:6]
        # Command limits constrain NEW goals, not raw sensor observations.
        # Holding the measured pose must not silently clamp or re-zero a joint.
        if len(self.target)!=6 or not all(math.isfinite(q) for q in self.target):
            raise RuntimeError('Invalid measured position')
        initial_measured=list(self.target)
        if any(mode==2 for mode in modes.values()):
            if measured_support is not None:
                previous=initial_measured
                saved=self.validate_support(measured_support(initial_measured))
            else:
                previous=resume_target(self.resume,self.target)
                saved=self.validate_support(self.resume.get("feedforward",[0.]*6))
            self.feedforward=[saved[i] if modes[i+1]==2 else 0. for i in range(6)]
            self.target=[previous[i] if modes[i+1]==2 else q for i,q in enumerate(self.target)]
        for i,m in enumerate(self.reader.motors[:6]):
            try:
                self.touched.append(m)
                if modes[i+1] == 0:
                    # Only a confirmed stopped motor needs cold initialization.
                    m.send_mit(self.target[i],0.,0.,0.,0.)
                    before_enable=time.monotonic()
                    m.enable()
                    measured=self.reader.read()[:6]
                    if time.monotonic()-before_enable>.1:
                        raise RuntimeError('Enable feedback deadline exceeded')
                    if any(not math.isfinite(q) or abs(q-t)>math.radians(5) for q,t in zip(measured,initial_measured)):
                        raise RuntimeError('Position moved during enable')
                command_stamp=time.time()
                self.send_control(i,(self.target[i],0.,*self.gains[i],self.feedforward[i]))
                self.check_status([i+1],command_stamp,2)
            except Exception:
                self.isolated.add(i+1);self.stop();raise

        self.ack_target=list(self.target);self.ack_feedforward=list(self.feedforward)

    def tick(self,loop_gap,target_provider=None,feedback=None):
        if not self.touched:return
        begin=time.monotonic() if feedback is None else feedback[1]
        q=self.reader.read() if feedback is None else feedback[0]
        age=time.monotonic()-begin
        self.timing=dict(loop_gap_ms=loop_gap*1000,feedback_age_ms=age*1000)
        if not math.isfinite(loop_gap) or loop_gap<0:
            raise RuntimeError('Invalid hold loop interval')
        if not 0<=age<=.1:
            raise RuntimeError(f'Stale motor position feedback: age={age*1000:.1f} ms, loop_gap={loop_gap*1000:.1f} ms')
        if loop_gap>.1:
            # A late ROS callback does not make this newly acquired sample stale.
            # Refresh the retained support, without advancing a goal or rebasing.
            self.late_callbacks+=1
            self.velocity_target=[0.]*6
        elif self.hold_pending:
            self.target=list(q[:6]);self.hold_pending=False
        elif target_provider is not None:self.target=list(target_provider(q,begin,time.monotonic()))
        if len(self.target)!=6:raise RuntimeError('Incomplete target')
        if any(not math.isfinite(v) or not math.isfinite(t) for v,t in zip(q[:6],self.target)):
            raise RuntimeError('Non-finite motor position or target')
        if len(self.velocity_target)!=6 or any(not math.isfinite(v) or abs(v)>2.5 for v in self.velocity_target):
            raise ValueError('Invalid MIT desired velocity (rad/s)')
        command_stamp=time.time()
        active=[i for i in range(len(self.touched)) if i+1 not in self.isolated]
        # Local submission times are diagnostic only. Keep the existing shared
        # batch timestamp and one receive deadline for all six joints.
        sent={}
        for i in active:
            sent[i+1]=time.time()
            self.send_control(i,(self.target[i],self.velocity_target[i],*self.gains[i],self.feedforward[i]))
        if active:
            try:self.check_status([i+1 for i in active],command_stamp,2)
            except TimeoutError as exc:
                evidence=getattr(exc,'ack_diagnostics',None)
                if isinstance(evidence,dict):
                    evidence['send_started_at']={str(k):v for k,v in sent.items()}
                raise
        if len(active)==6:self.ack_target=list(self.target);self.ack_feedforward=list(self.feedforward);self.ack_velocity=list(self.velocity_target)
        return q

    def send_control(self,index,command):
        self.reader.motors[index].send_mit(*command)
        # A return confirms transport submission, not a separate per-joint ACK.
        # Record after EACH send so partial batches never invent unsent gains.
        self.sent_control[index]=tuple(command)

    def restore_sent_control(self):
        """Teaching failure recovery only; preserve each submitted MIT tuple."""
        if any(command is None for command in self.sent_control):
            raise RuntimeError('Incomplete last transmitted arm control')
        self.target=[c[0] for c in self.sent_control]
        self.velocity_target=[c[1] for c in self.sent_control]
        self.gains=tuple((c[2],c[3]) for c in self.sent_control)
        self.feedforward=[c[4] for c in self.sent_control]

    def hold_velocity(self):
        """Remove only moving feedforward on transport shutdown; retain support."""
        if self.ack_target is None or not any(self.ack_velocity):return
        for i in range(len(self.touched)):
            if i+1 not in self.isolated:
                self.send_control(i,(self.ack_target[i],0.,*self.gains[i],self.ack_feedforward[i]))
        self.velocity_target=[0.]*6;self.ack_velocity=[0.]*6

    def stop(self):
        """Request a measured-pose hold on the next fresh tick; never release torque."""
        self.velocity_target=[0.]*6
        self.hold_pending=True


def status_matches(cid,received,since,now,mode,allow_fault=False):
    """Validate fresh post-command RS status, including running/stopped mode."""
    cid &= 0x1fffffff
    if cid>>24!=2 or (cid&255)!=0xfd or not 1<=((cid>>8)&255)<=7:return None
    if received is None or not all(math.isfinite(v) for v in (received,since,now)):return None
    if received<since or not 0<=now-received<.1:return None
    mid=(cid>>8)&255;fault=(cid>>16)&63
    if fault and not allow_fault:raise MotorFault(mid,fault)
    return mid if mode is None or ((cid>>22)&3)==mode else None
