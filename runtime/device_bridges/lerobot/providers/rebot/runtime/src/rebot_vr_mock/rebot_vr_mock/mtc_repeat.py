"""Pure contracts for a native MTC approach + closed two-state repeat."""
import copy
import math
from dataclasses import dataclass


def endpoints(segment):
    t=segment.trajectory.joint_trajectory
    if not t.points or len(set(t.joint_names))!=len(t.joint_names):raise ValueError('Empty/invalid MTC trajectory')
    result=[]
    for p in (t.points[0],t.points[-1]):
        if len(p.positions)!=len(t.joint_names) or not all(math.isfinite(x) for x in p.positions):raise ValueError('Invalid joints')
        result.append(dict(zip(t.joint_names,p.positions)))
    return result


def same(a,b):
    return a.keys()==b.keys() and all(abs(a[k]-b[k])<1e-6 for k in a)


def cycle_solution(solution):
    moving=[s for s in solution.sub_trajectory if s.trajectory.joint_trajectory.points]
    if len(moving)!=3:raise ValueError('Select the complete approach + State 2 + State 1 solution')
    a,b,c=map(endpoints,moving)
    if not same(a[1],b[0]) or not same(b[1],c[0]) or not same(c[1],b[0]):raise ValueError('Repeat trajectory is not a continuous closed cycle')
    result=copy.deepcopy(solution)
    result.sub_trajectory=copy.deepcopy(moving[1:])
    result.sub_solution=[]
    return result


@dataclass(frozen=True)
class RepeatClock:
    started:float
    duration:float=600.
    def remaining(self,now):return max(0.,self.started+self.duration-now)
    def expired(self,now):return self.remaining(now)==0.
