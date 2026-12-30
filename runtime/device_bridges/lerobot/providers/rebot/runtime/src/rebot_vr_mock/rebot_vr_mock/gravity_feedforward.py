"""Bounded gravity feedforward blending; no torque lifecycle or motor writes."""
import math

# Both solvers operate in the RS motor frame (positive raw motor radians).
RS_GRAVITY_SCALE = (1., .98, .98, 1., 1., 1.)

class GravityBlend:
    def __init__(self,duration=.5):
        if not math.isfinite(duration) or duration<=0:raise ValueError('Invalid gravity transition duration')
        self.duration=duration;self.samples={};self.starts={}
    @staticmethod
    def valid(values):
        q=list(values)
        if len(q)!=6 or any(not math.isfinite(v) or abs(v)>limit for v,limit in zip(q,(36.,36.,36.,14.,14.,14.))):
            raise ValueError('Invalid/out-of-range gravity torque')
        return q
    def update(self,side,values,stamp):
        if side not in ('left','right') or not math.isfinite(stamp):raise ValueError('Invalid gravity source')
        q=self.valid(values);self.samples[side]=(q,stamp)
    def step(self,side,previous,now):
        old=self.valid(previous)
        target,stamp=self.samples.get(side,([],float('-inf')))
        if not math.isfinite(now) or not 0<=now-stamp<=.1:raise ValueError('Stale gravity feedforward; retain last torque and HOLD')
        if side not in self.starts:self.starts[side]=(now,old)
        started,initial=self.starts[side];t=min(1.,max(0.,(now-started)/self.duration));weight=t*t*(3-2*t)
        return self.valid([a+weight*(b-a) for a,b in zip(initial,target)])
