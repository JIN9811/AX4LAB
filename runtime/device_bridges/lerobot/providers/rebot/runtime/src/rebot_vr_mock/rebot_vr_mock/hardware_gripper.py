"""RS motor7 impedance, matching installed LeRobot RS profile (not position MIT).

kp12/kd0.05; target velocity LPF0.3 and cap3rad/s; torque moving3.5,
stationary1Nm; firmware MIT damping1.5. Native raw positive = opening.
"""
from dataclasses import dataclass
import math
import time
from .gripper_width import LEGACY_OPEN_RAD, open_position
from .gripper_haptics import ContactDetector
from .hardware_hold import MotorFault,read_running_modes,resume_target
from .rs_status import STATUS_REPLY_TIMEOUT, StatusTimeout

OPEN_POSITION=LEGACY_OPEN_RAD  # Legacy direct, unreferenced controller
ACK_RETRY_AFTER = .020
MAX_FEEDBACK_AGE = .1

@dataclass(frozen=True)
class GripperControlConfig:
    damping: float = 1.5
    moving_torque_limit: float = 3.5
    holding_torque_limit: float = 1.0

    def __post_init__(self):
        # RS-00 command encoding limits in the installed MotorBridge catalog.
        for name,maximum in (('damping',5.),('moving_torque_limit',14.),('holding_torque_limit',14.)):
            value=getattr(self,name)
            if isinstance(value,bool) or not math.isfinite(value) or not 0<=value<=maximum:
                raise ValueError(f'gripper_{name} must be finite and between 0 and {maximum}')

    def cli_args(self):
        return [part for name in ('damping','moving_torque_limit','holding_torque_limit')
                for part in ('--gripper-'+name.replace('_','-'),str(getattr(self,name)))]

    @classmethod
    def from_args(cls,args):
        return cls(*(getattr(args,'gripper_'+name,getattr(cls(),name))
                     for name in ('damping','moving_torque_limit','holding_torque_limit')))

    @classmethod
    def add_arguments(cls,parser):
        for name in ('damping','moving_torque_limit','holding_torque_limit'):
            parser.add_argument('--gripper-'+name.replace('_','-'),type=float,default=getattr(cls(),name))


class Impedance:
    def __init__(self,config=None):
        self.config=config or GripperControlConfig()
        self.previous=None

    def torque(self,target,position,velocity,now):
        if not all(math.isfinite(v) for v in (target,position,velocity,now)):
            raise ValueError('Non-finite gripper state')
        target_velocity=measured_velocity=0.
        if self.previous is not None:
            t,p,v,stamp=self.previous;dt=now-stamp
            if dt<=0:raise RuntimeError('Non-increasing gripper sample time')
            if dt<=.1:
                target_velocity=max(-3.,min(3.,.3*(target-t)/dt+.7*v))
                measured_velocity=(position-p)/dt
            else:
                # GripperSession already checked the new sample's acquisition age.
                # Discard old finite-difference history after a scheduling gap;
                # use the freshly read velocity and retain the same torque caps.
                measured_velocity=velocity
        self.previous=(target,position,target_velocity,now)
        limit=self.config.moving_torque_limit if abs(measured_velocity)>.25 else self.config.holding_torque_limit
        return max(-limit,min(limit,12.*(target-position)+.05*(target_velocity-velocity)))

class GripperSession:
    def __init__(self,reader,status,config=None):
        self.config=config or GripperControlConfig()
        self.max_open=open_position(getattr(reader,'side',None))
        self.reader=reader;self.motor=reader.motors[6];self.status=status
        self.touched=False;self.target=None;self.impedance=Impedance(self.config);self.tracking=False
        self.isolated=False
        self.resume=None;self.ack_target=None
        self.measured_start_pending_ack=False
        self.ack_retries = 0
        self.ack_retries_recovered = 0
        self.feedback_refreshes = 0
        self.feedback_refreshes_recovered = 0
        self.contact=ContactDetector();self.contact_event=None

    def check_status(self, stamp, **wait):
        try:self.status([7], stamp, 2, **wait)
        except MotorFault:
            self.isolated=True;raise

    def send_control(self, torque, deadline):
        command = (0., 0., 0., self.config.damping, torque)
        stamp = time.time()
        self.motor.send_mit(*command)
        try:
            self.check_status(stamp, timeout_s=min(ACK_RETRY_AFTER, deadline - time.monotonic()))
        except StatusTimeout as exc:
            if exc.observed_modes or time.monotonic() >= deadline:
                raise
            # A missing reply does not say whether the motor applied the command.
            # Resend the identical MIT value once within the original feedback budget.
            self.ack_retries += 1
            stamp = time.time()
            self.motor.send_mit(*command)
            self.check_status(stamp, timeout_s=deadline - time.monotonic())
            self.ack_retries_recovered += 1

    def start(self,*,from_measurement=False):
        if self.motor.robstride_get_param_i8(0x7005,100)!=0:
            raise RuntimeError('Gripper existing mode must be native MIT')
        mode=read_running_modes([(7,self.motor)],self.status)[7]
        measured=self.reader.read();position=measured[6]
        # Hold actual feedback without clamping/re-zeroing it. Command bounds
        # still apply to every new requested opening in tick().
        if not math.isfinite(position):
            raise RuntimeError('Non-finite gripper feedback')
        self.target=position;self.touched=True
        if mode == 2:
            if not from_measurement:self.target=resume_target(self.resume,[position])[0]
            # Keep the existing startup setpoint. A mode observation alone
            # does not confirm that the motor received an impedance command.
            self.measured_start_pending_ack=from_measurement
            self.ack_target=self.target
            self.last_measured=tuple(measured)
            return
        self.motor.send_mit(0.,0.,0.,0.,0.)
        before=time.monotonic();self.motor.enable()
        measured=self.reader.read();fresh=measured[6]
        if time.monotonic()-before>.1 or abs(fresh-position)>math.radians(5):
            raise RuntimeError('Gripper moved or feedback delayed during enable')
        stamp=time.time();self.motor.send_mit(0.,0.,0.,self.config.damping,0.);self.check_status(stamp)
        self.ack_target=self.target
        self.last_measured=tuple(measured)

    def tick_with_arm(self,position,acquired,target_provider,arm_step,executor):
        """Overlap motor7's parameter wait with motors1–6; keep ACK reads serial.

        Caller has drained the position batch. Always drain velocity before
        returning, including arm faults, so the next tick cannot overlap reads.
        """
        if not self.touched or self.isolated:
            arm_step();return
        future=executor.submit(self.motor.robstride_get_param_f32_host_id,0x701B,0xFD,100)
        try:
            arm_step()
        except BaseException as arm_error:
            # Preserve both failures. The arm exception remains authoritative.
            try:
                if not math.isfinite(future.result()):
                    raise ValueError('Invalid velocity response')
            except Exception as velocity_error:
                arm_error.concurrent_velocity_failure = dict(
                    motor_id=7, register='0x701B', host_id='0xFD',
                    exception=type(velocity_error).__name__, error=str(velocity_error))
            raise
        velocity=future.result()
        # A valid seven-motor batch can finish just inside the 100 ms budget,
        # then age out while the arm ACK/velocity transaction completes. Do
        # not latch that single scheduling/transport delay as a permanent fault.
        # All previous reads are drained: retry observation once through the
        # same calibrated reader, with a new acquisition START time. Never
        # relabel the old sample as fresh or extend its allowed age.
        refresh=time.monotonic()-acquired>MAX_FEEDBACK_AGE
        if refresh:
            self.feedback_refreshes+=1
            acquired=time.monotonic()
            position=self.reader.read()[6]
            velocity=self.motor.robstride_get_param_f32_host_id(0x701B,0xFD,100)
        self.tick(position,acquired,target_provider,velocity=velocity)
        if refresh:self.feedback_refreshes_recovered+=1

    def tick(self,position,acquired,target_provider,*,velocity=None):
        self.contact_event=None
        if not self.touched or self.isolated:return
        # Same motor's position transaction has completed before requesting velocity.
        if velocity is None:
            velocity=self.motor.robstride_get_param_f32_host_id(0x701B,0xFD,100)
        now=time.monotonic()
        if not 0<=now-acquired<=MAX_FEEDBACK_AGE:
            raise RuntimeError(f'Stale gripper feedback: age={(now-acquired)*1000:.1f} ms')
        goal=target_provider(now)
        if goal is None:
            if self.tracking:
                self.target=position;self.impedance=Impedance(self.config)
            self.tracking=False
        else:
            if not math.isfinite(goal) or not 0<=goal<=self.max_open:
                raise ValueError('Gripper goal out of bounds')
            self.target=goal;self.tracking=True
        torque=self.impedance.torque(self.target,position,velocity,now)
        self.send_control(torque, min(now + STATUS_REPLY_TIMEOUT, acquired + MAX_FEEDBACK_AGE))
        self.ack_target=self.target
        self.measured_start_pending_ack=False
        if self.contact.update(position,velocity,self.target,self.tracking,now):
            self.contact_event=now

    def stop(self):
        """Next tick captures measured opening and continues impedance hold."""
        self.tracking=True
        self.impedance=Impedance(self.config)
