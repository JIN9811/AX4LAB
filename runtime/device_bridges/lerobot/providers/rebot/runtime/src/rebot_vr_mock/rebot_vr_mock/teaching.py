"""Hand-guiding transitions in the existing MIT session; no device lifecycle IO.

Seeed example 10 velocity lock (6415d431): rest holds a target; hand motion
follows feedback. Keep the existing position-support bias across entry/exit.
This is not a calibrated payload model or a measurement of human intent.
"""
import math
from functools import lru_cache
import numpy as np
from scipy.spatial.transform import Rotation
from .measured_kinematics import MeasuredKinematics
from .workcell import data_root


@lru_cache(maxsize=1)
def teaching_kinematics():
    # Stateless FK shared by both arms; all sample/filter state stays per arm.
    return MeasuredKinematics(data_root()/'vendor/RS/urdf/ReBot_Arm_RS.urdf')


class TeachingMotion:
    """Finite-difference TCP speed at the TCP origin, not at the world origin.

    Base translation and its fixed 45-degree rotation do not change speed norms.
    Use actual sample intervals; RS mechVel is not assumed to be calibrated.
    """
    def __init__(self):
        self.previous=None;self.filtered=np.zeros(6);self.speed=(0.,0.)

    def sample(self,q,now):
        pose=teaching_kinematics().tcp(q)
        previous=self.previous;self.previous=(pose,now)
        dt=0. if previous is None else now-previous[1]
        if not 0<dt<=.1:
            self.filtered[:]=0.;self.speed=(0.,0.);return 0.
        old=previous[0]
        linear=(np.asarray(pose.position)-old.position)/dt
        angular=(Rotation.from_quat(pose.quaternion)*Rotation.from_quat(old.quaternion).inv()).as_rotvec()/dt
        alpha=-math.expm1(-dt/.03)
        self.filtered+=alpha*(np.r_[linear,angular]-self.filtered)
        self.speed=(float(np.linalg.norm(self.filtered[:3])),float(np.linalg.norm(self.filtered[3:])))
        return dt


class TeachingControl:
    duration = .5
    compliant_gains = ((8.,1.),)*6
    def __init__(self):
        self.phase='HOLD';self.reason='';self.started=None;self.original=None;self.pending_phase=None
        self.motion='LOCKED';self.motion_sample=TeachingMotion();self.quiet_since=None
        self.lock_restored=True
        self.support_bias=[0.]*6;self.integral=[0.]*6
        self.motion_started=None;self.motion_gains=None;self.motion_bias=[0.]*6

    @property
    def engaged(self):return self.phase!='HOLD'

    def begin(self,session):
        if self.engaged:return
        self.original=tuple(session.gains)
        self.phase='ENTERING';self.reason='';self.started=None
        self.motion='LOCKED';self.motion_sample=TeachingMotion();self.quiet_since=None
        self.lock_restored=True
        self.support_bias=[0.]*6;self.integral=[0.]*6
        self.motion_started=None;self.motion_gains=None;self.motion_bias=[0.]*6
        session.hold_pending=False

    def request_stop(self,reason='user'):
        if not self.engaged or self.phase=='EXITING':return
        self.phase='EXITING';self.reason=reason;self.started=None;self.pending_phase=None

    @staticmethod
    def validate(measured,now):
        if len(measured)!=6 or not all(math.isfinite(x) for x in [*measured,now]):
            raise ValueError('Invalid teaching feedback')

    def step(self,session,measured,now):
        self.validate(measured,now)
        if not self.engaged:return session.target
        session.velocity_target=[0.]*6
        dt=self.motion_sample.sample(measured,now)
        if self.phase=='ACTIVE':return self.active_target(session,measured,now,dt)
        if self.started is None:
            self.started=now;self.anchor=list(measured);self.start_gains=tuple(session.gains)
            self.bias=[kp*(t-q) for (kp,_),t,q in zip(session.gains,session.target,measured)]
            if self.phase=='ENTERING':self.support_bias=list(self.bias)
        alpha=min(1.,max(0.,(now-self.started)/self.duration));alpha=alpha*alpha*(3-2*alpha)
        # Enter LOCKED with the proven normal HOLD gains, not a freely drifting
        # low-gain equilibrium. Compliance is enabled only after a detected push.
        desired=self.original
        session.gains=tuple(tuple(a+alpha*(b-a) for a,b in zip(old,new)) for old,new in zip(self.start_gains,desired))
        # Do not discard the already-established support as stiffness decreases.
        # Encoding bias in target keeps existing partial-send/exit recovery exact.
        target=[q+b/kp for q,b,(kp,_) in zip(self.anchor,self.bias,session.gains)]
        if alpha>=1:self.pending_phase='ACTIVE' if self.phase=='ENTERING' else 'HOLD'
        return target

    def active_target(self,session,measured,now,dt):
        linear,angular=self.motion_sample.speed
        progress=1. if self.motion_started is None else min(1.,max(0.,(now-self.motion_started)/self.duration))
        if dt:
            release=linear>.04 or angular>.08
            quiet=linear<.02 and angular<.04
            if self.motion=='LOCKED' and progress==1. and release:
                self.change_motion('FOLLOW',session,measured,now)
            if self.motion=='FOLLOW':
                self.anchor=list(measured)
                if quiet:
                    if self.quiet_since is None:self.quiet_since=now
                    elif now-self.quiet_since>=.15:self.change_motion('LOCKED',session,measured,now)
                else:self.quiet_since=None
            if self.motion=='LOCKED':
                # Integrate geometric error, never the encoded support offset.
                # Retain, rather than abruptly clear, correction during FOLLOW.
                self.integral=[max(-.3,min(.3,i+(t-q)*min(dt,.02)))
                               for i,t,q in zip(self.integral,self.anchor,measured)]
        else:self.quiet_since=None  # missing time is neither a push nor a quiet interval
        progress=1. if self.motion_started is None else min(1.,max(0.,(now-self.motion_started)/self.duration))
        weight=progress*progress*(3-2*progress)
        desired=self.compliant_gains if self.motion=='FOLLOW' else self.original
        initial=self.motion_gains or session.gains
        session.gains=tuple(tuple(a+weight*(b-a) for a,b in zip(old,new)) for old,new in zip(initial,desired))
        self.lock_restored=self.motion=='LOCKED' and progress==1.
        return [t+(b+i+(1-weight)*transient)/kp for t,b,i,transient,(kp,_) in
                zip(self.anchor,self.support_bias,self.integral,self.motion_bias,session.gains)]

    def change_motion(self,motion,session,measured,now):
        self.motion=motion;self.quiet_since=None;self.anchor=list(measured)
        self.motion_started=now;self.motion_gains=tuple(session.gains)
        # Capture the last actually transmitted position support, then smoothly
        # remove only the transient hand-push resistance when following.
        self.motion_bias=[kp*(t-q)-b-i for (kp,_),t,q,b,i in
                          zip(session.gains,session.target,measured,self.support_bias,self.integral)]

    def finish(self,session,measured):
        """Shutdown: restore HOLD at a fresh measured pose without dropping support.

        Caller validates feedback freshness and transmits via HoldSession.tick.
        No stop, disable, enable, reset or zero command exists here.
        """
        self.validate(measured,0.)
        if not self.engaged:return
        bias=[kp*(t-q) for (kp,_),t,q in zip(session.gains,session.target,measured)]
        session.gains=self.original
        session.target=[q+b/kp for q,b,(kp,_) in zip(measured,bias,session.gains)]
        session.velocity_target=[0.]*6;session.hold_pending=False
        self.pending_phase='HOLD';self.reason='transport closing'

    def acknowledge(self):
        # Phase is observable only after the owner confirms the arm command.
        if self.pending_phase is not None:
            self.phase=self.pending_phase;self.pending_phase=None

    def transmission_failed(self):
        # Restart a HOLD transition from each joint's last transmitted command.
        self.phase='EXITING';self.started=None;self.pending_phase=None
        self.reason='command transmission failed'

    def status(self):
        return dict(phase=self.phase,reason=self.reason,
                    motion=self.motion if self.phase=='ACTIVE' else self.phase,
                    lock_ready=self.phase=='ACTIVE' and self.lock_restored,
                    speed_m_s=self.motion_sample.speed[0],speed_rad_s=self.motion_sample.speed[1],
                    support_bias_nm=list(self.support_bias),integral_nm=list(self.integral))
