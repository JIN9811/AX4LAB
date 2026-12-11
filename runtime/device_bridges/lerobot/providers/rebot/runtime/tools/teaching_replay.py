"""Pure validation/barrier for explicitly prepared teaching replay cohorts.

No transport, motor access, clocks or side effects. The adapter holds its lock
while changing cohort state; sampling follows the existing arm controller clock
(local owner elapsed time or goal-bound virtual JTC trajectory feedback).
"""
import bisect
import math
import re


def controller_parts(name):
    match=re.fullmatch(r'physical_(left|right)_(arm|gripper)_controller',name)
    if not match:raise ValueError('Unknown replay controller')
    return match.groups()


def motor_target(names, positions):
    from rebot_vr_mock.planning_gripper import trajectory_target
    return trajectory_target(names[0].split('_')[0], names, positions)



def extrema(coeff):
    _,b,c,d=coeff
    if abs(d)<1e-18:return [-b/(2*c)] if abs(c)>1e-18 else []
    disc=4*c*c-12*d*b
    if disc<0:return []
    root=math.sqrt(disc)
    return [(-2*c-root)/(6*d),(-2*c+root)/(6*d)]


def polynomial(coeff,u):
    return ((coeff[3]*u+coeff[2])*u+coeff[1])*u+coeff[0]


class ReplayPath:
    def __init__(self,controller,data):
        self.side,self.kind=controller_parts(controller)
        if not isinstance(data,dict) or set(data)!={'joint_names','points'}:raise ValueError('Invalid replay path fields')
        self.names=tuple(f'{self.side}_'+('joint' if self.kind=='arm' else 'gripper_joint')+str(i) for i in range(1,7 if self.kind=='arm' else 3))
        names=data['joint_names'];points=data['points']
        if not isinstance(names,list) or len(names)!=len(self.names) or set(names)!=set(self.names):raise ValueError('Incorrect replay joints')
        if not isinstance(points,list) or not 2<=len(points)<=180001:raise ValueError('Invalid replay point count')
        order=[names.index(n) for n in self.names];rows=[]
        for p in points:
            if not isinstance(p,dict) or set(p)!={'time_from_start_s','positions','velocities'}:raise ValueError('Invalid replay point fields')
            t=p['time_from_start_s'];q=p['positions'];v=p['velocities']
            if isinstance(t,bool) or not isinstance(t,(int,float)) or not math.isfinite(t) or not 0<=t<=86400:raise ValueError('Invalid replay time')
            if not isinstance(q,list) or not isinstance(v,list) or len(q)!=len(names) or len(v)!=len(names):raise ValueError('Incomplete replay q/v')
            if any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in q+v):raise ValueError('Nonfinite replay q/v')
            ns=round(t*1e9)
            if rows and ns<=rows[-1][0]:raise ValueError('Non-increasing replay time')
            rows.append((ns,tuple(q[i] for i in order),tuple(v[i] for i in order)))
        if rows[0][0]!=0 or any(abs(x)>1e-6 for x in (*rows[0][2],*rows[-1][2])):raise ValueError('Replay requires zero initial/final velocity and time zero')
        self.rows=tuple(rows);self.times=tuple(row[0]/1e9 for row in rows);self.duration=self.times[-1]
        if self.kind=='gripper':
            for _,q,_ in rows:motor_target(self.names,q)
            for i in range(len(rows)-1):
                coeff=self.coefficients(i);checks={0.,1.}
                for c in [*coeff,tuple(a-b for a,b in zip(coeff[0],coeff[1]))]:checks.update(u for u in extrema(c) if 0<u<1)
                for u in checks:motor_target(self.names,[polynomial(c,u) for c in coeff])
    def coefficients(self,i):
        a,b=self.rows[i:i+2];dt=(b[0]-a[0])/1e9
        return [(q0,dt*v0,3*(q1-q0)-dt*(2*v0+v1),-2*(q1-q0)+dt*(v0+v1)) for q0,v0,q1,v1 in zip(a[1],a[2],b[1],b[2])]
    def sample(self,elapsed):
        if not math.isfinite(elapsed) or elapsed<0:raise ValueError('Invalid owner elapsed time')
        if elapsed<=0:return list(self.rows[0][1])
        if elapsed>=self.duration:return list(self.rows[-1][1])
        i=bisect.bisect_right(self.times,elapsed)-1;u=(elapsed-self.times[i])/(self.times[i+1]-self.times[i])
        return [polynomial(c,u) for c in self.coefficients(i)]
    def matches(self,other):
        if self.names!=other.names or len(self.rows)!=len(other.rows):return False
        return all(a[0]==b[0] and all(abs(x-y)<=1e-9 for x,y in zip((*a[1],*a[2]),(*b[1],*b[2]))) for a,b in zip(self.rows,other.rows))


class ReplayCoordinator:
    def __init__(self):
        self.identifier=None;self.paths={};self.state='idle';self.reason='';self.joined=set();self.finished=set();self.prepared=set();self.arm_ids={};self.expires=0.
    @property
    def inflight(self):return self.joined-self.finished
    @property
    def busy(self):return self.state in ('prepared','active') or bool(self.inflight)
    def prepare(self,request,now):
        if self.busy:raise ValueError('Replay cohort busy')
        if not isinstance(request,dict) or set(request)!={'op','id','ttl_s','controllers'} or request['op']!='prepare':raise ValueError('Invalid prepare request')
        if not isinstance(request['id'],str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,95}',request['id']):raise ValueError('Invalid replay ID')
        ttl=request['ttl_s']
        if isinstance(ttl,bool) or not isinstance(ttl,(int,float)) or not math.isfinite(ttl) or not 0<ttl<=5:raise ValueError('Replay TTL must be at most 5 seconds')
        raw=request['controllers']
        if not isinstance(raw,dict) or len(raw) not in (2,4):raise ValueError('Replay requires paired arm and gripper controllers')
        paths={name:ReplayPath(name,path) for name,path in raw.items()}
        for path in paths.values():
            if any(f'physical_{path.side}_{kind}_controller' not in paths for kind in ('arm','gripper')):raise ValueError('Missing replay side peer')
        times=next(iter(paths.values())).times
        if any(p.times!=times for p in paths.values()):raise ValueError('Replay controller times must match')
        self.identifier=request['id'];self.paths=paths;self.state='prepared';self.reason='';self.expires=now+ttl
        self.joined=set();self.finished=set();self.prepared=set();self.arm_ids={}
    def expire(self,now):
        if self.state=='prepared' and self.joined!=set(self.paths) and now>=self.expires:self.state='failed';self.reason='Replay peer deadline expired; no motion authorized';return True
        return False
    def join(self,controller,path,now):
        if controller not in self.paths or not self.paths[controller].matches(ReplayPath(controller,path)):raise ValueError('Incoming trajectory does not match prepared q/v/t')
        self.reserve(controller,now)
    def reserve(self,controller,now):
        self.expire(now)
        if self.state!='prepared' or controller not in self.paths or controller in self.joined:raise ValueError('Replay cohort unavailable or duplicate goal')
        self.joined.add(controller)
    def ready(self,controller,buffer_id=None):
        if self.state!='prepared' or controller not in self.joined:raise ValueError('Replay goal not reserved')
        path=self.paths[controller]
        if path.kind=='arm':
            if not buffer_id:raise ValueError('Arm buffer not confirmed')
            self.arm_ids[path.side]=buffer_id
        self.prepared.add(controller)
    def can_activate(self):return self.state=='prepared' and self.prepared==set(self.paths) and self.joined==set(self.paths)
    def activate(self,now):
        self.expire(now)
        if not self.can_activate():raise ValueError('Replay peers or owner buffers not ready')
        self.state='active'
    def cancel(self,identifier,reason):
        if identifier!=self.identifier:raise ValueError('Replay ID does not match active cohort')
        self.state='failed';self.reason=reason
    def complete(self,controller):
        self.finished.add(controller)
        if self.state=='active' and self.finished==set(self.paths):self.state='complete'
