"""Freshness and clutch gate for the explicitly enabled first physical arm."""
import math
from .control import JointMap,command_current
from .hardware_hold import BOUNDS

class HardwareVRGate:
    def __init__(self,side="left"):
        self.enabled=False;self.blocked=True;self.grip=False;self.feedback_time=-math.inf
        self.input_time=-math.inf;self.engaged_at=math.inf;self.candidate=None;self.measured=None
        self.names=tuple(f'{side}_joint{i}' for i in range(1,7));self.mapping=JointMap(self.names,BOUNDS)
    def feedback(self,q,stamp):
        if len(q)!=6 or not all(math.isfinite(v) for v in q):raise ValueError('Invalid physical feedback')
        self.measured=tuple(q);self.feedback_time=stamp
    def input(self,grip,valid,stamp,now):
        if not valid or not 0<=now-stamp<=.2 or stamp<self.input_time:
            self.blocked=True;self.grip=False;self.candidate=None;return
        if stamp-self.input_time>.2:self.blocked=True;self.candidate=None
        was_grip=self.grip;self.input_time=stamp;self.grip=grip
        if not grip:self.blocked=False;self.candidate=None
        elif not was_grip:self.engaged_at=now;self.candidate=None
    def enable(self,now):
        if not 0<=now-self.feedback_time<=.1 or not 0<=now-self.input_time<=.2 or self.grip or self.blocked:
            raise ValueError('Fresh feedback and released, valid controller required')
        self.enabled=True;self.candidate=None
    def hold(self):
        self.enabled=False;self.blocked=True;self.candidate=None
    def ik(self,q,stamp):
        self.candidate=(stamp,self.mapping.validate(self.names,q))
    def allowed(self,now):
        if not 0<=now-self.feedback_time<=.1:raise RuntimeError('Physical feedback stale')
        if not 0<=now-self.input_time<=.2:self.blocked=True;self.candidate=None
        return self.enabled and self.grip and not self.blocked
    def goal(self,now):
        if not self.allowed(now) or self.candidate is None:return None
        stamp,q=self.candidate
        return q if command_current(stamp,self.engaged_at,now) else None
