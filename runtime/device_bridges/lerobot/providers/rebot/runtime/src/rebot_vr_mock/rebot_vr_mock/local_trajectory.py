"""One buffered MoveIt trajectory; q and dq/dt share one time and polynomial.

Cubic (q,v) / quintic (q,v,a) follows Jazzy JTC spline representation.
No ROS, CAN, interpolation timer, or hardware lifecycle in this module.
"""
import bisect
import math
import numpy as np
from .hardware_hold import BOUNDS

class Trajectory:
    def __init__(self,points):
        if len(points)<2:raise ValueError('At least two trajectory points required')
        self.points=[];self.segments=[]
        acceleration=bool(points[0].get('a'))
        for p in points:
            row={k:list(p[k]) for k in ('q','v')}
            row['t']=float(p['t']);row['a']=list(p.get('a',[]))
            if any(len(row[k])!=6 for k in ('q','v')) or bool(row['a'])!=acceleration or (acceleration and len(row['a'])!=6):
                raise ValueError('Expected complete, consistent six-joint q/v[/a]')
            if not all(math.isfinite(x) for x in [row['t'],*row['q'],*row['v'],*row['a']]):raise ValueError('Nonfinite trajectory')
            if self.points and row['t']<=self.points[-1]['t']:raise ValueError('Non-increasing trajectory time')
            self.points.append(row)
        if self.points[0]['t']!=0.:raise ValueError('Trajectory must start at time zero')
        if any(abs(v)>1e-6 for v in self.points[-1]['v']):
            raise ValueError('Final trajectory velocity must be zero')
        self.times=[p['t'] for p in self.points];self.duration=self.times[-1]
        # Permit the already-existing measured-home recovery interval, never
        # extend it beyond the retained start or the normal model bounds.
        bounds=[(min(lo,q),max(hi,q)) for q,(lo,hi) in zip(self.points[0]['q'],BOUNDS)]
        for a,b in zip(self.points,self.points[1:]):
            d=b['t']-a['t'];coeff=[]
            for j in range(6):
                c0=a['q'][j];c1=d*a['v'][j];delta=b['q'][j]-c0
                if acceleration:
                    c2=.5*d*d*a['a'][j]
                    r=delta-c1-c2;s=d*b['v'][j]-c1-2*c2;z=d*d*b['a'][j]-2*c2
                    c=[c0,c1,c2,10*r-4*s+.5*z,-15*r+7*s-z,6*r-3*s+.5*z]
                else:c=[c0,c1,3*delta-2*c1-d*b['v'][j],-2*delta+c1+d*b['v'][j]]
                dc=np.polynomial.polynomial.polyder(c)
                dd=np.polynomial.polynomial.polyder(dc)
                extrema=lambda polynomial:[float(x.real) for x in np.polynomial.polynomial.polyroots(polynomial) if abs(x.imag)<1e-9 and 0<x.real<1]
                lo,hi=bounds[j]
                if any(not lo-1e-9<=np.polynomial.polynomial.polyval(x,c)<=hi+1e-9 for x in [0.,1.,*extrema(dc)]):
                    raise ValueError('Trajectory spline exceeds position limits')
                if any(abs(np.polynomial.polynomial.polyval(x,dc)/d)>2.5+1e-9 for x in [0.,1.,*extrema(dd)]):
                    raise ValueError('Trajectory spline exceeds velocity limit')
                coeff.append(tuple(c))
            self.segments.append((d,coeff))
    def sample(self,elapsed):
        if not math.isfinite(elapsed):raise ValueError('Invalid sample time')
        if elapsed<=0:return list(self.points[0]['q']),[0.]*6
        if elapsed>=self.duration:return list(self.points[-1]['q']),[0.]*6
        i=bisect.bisect_right(self.times,elapsed)-1;d,coeff=self.segments[i];u=(elapsed-self.times[i])/d
        q=[];v=[]
        # Tiny scalar Horner loops: no numpy allocation in the motor hot path.
        for c in coeff:
            pos=c[-1];vel=0.
            for value in reversed(c[:-1]):vel=vel*u+pos;pos=pos*u+value
            q.append(pos);v.append(vel/d)
        return q,v

class Playback:
    def __init__(self,identifier,trajectory):
        self.id=identifier;self.trajectory=trajectory;self.started=None;self.elapsed=0.;self.state='ready'
    def cancel(self):
        self.state='canceled'
    def sample(self,now,held):
        if self.state=='canceled':return list(held),[0.]*6
        if self.started is None:
            if any(abs(a-b)>1e-4 for a,b in zip(held,self.trajectory.points[0]['q'])):
                raise ValueError('Buffered trajectory start no longer matches retained target')
            self.started=now;self.state='running';return list(held),[0.]*6
        self.elapsed=now-self.started
        if self.elapsed<0:raise ValueError('Monotonic clock moved backwards')
        if self.elapsed>=self.trajectory.duration:self.state='done'
        return self.trajectory.sample(self.elapsed)
    def status(self):
        return dict(id=self.id,state=self.state,elapsed=self.elapsed,duration=self.trajectory.duration)
