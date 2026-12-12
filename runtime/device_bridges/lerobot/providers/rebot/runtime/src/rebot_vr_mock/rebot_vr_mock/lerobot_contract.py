"""Fresh final VR references carried through LeRobot, without changing units."""
import math
import secrets

JOINT_NAMES=tuple(n for s in ('left','right') for n in
                 (*[f'{s}_joint{i}' for i in range(1,7)],f'{s}_gripper_joint1'))
ACTION_NAMES=tuple(n+'.pos' for n in JOINT_NAMES)


def validate_action(action):
    if set(action)!=set(ACTION_NAMES):raise ValueError('action keys do not match the VR joint schema')
    values={n:float(action[n]) for n in ACTION_NAMES}
    if not all(math.isfinite(v) for v in values.values()):raise ValueError('non-finite action')
    return values


class ReferenceExchange:
    """Called under the broker lock; one outstanding, single-use action ticket."""
    def __init__(self):
        self.latest=None;self.pending=None

    def update(self,action,received,stamp):
        if not math.isfinite(received) or not math.isfinite(stamp):raise ValueError('invalid timestamp')
        self.latest={'action':validate_action(action),'time':received,'stamp':stamp}

    @staticmethod
    def fresh(sample,now):
        if sample is None or not 0<=now-sample['time']<=.1:raise ValueError('missing/stale VR reference')

    def issue(self,now):
        self.fresh(self.latest,now)
        ticket=secrets.token_hex(16)
        self.pending=(ticket,self.latest)
        return {'ticket':ticket,'action':dict(self.latest['action'])}

    def accept(self,ticket,action,now):
        pending=self.pending;self.pending=None
        if pending is None or ticket!=pending[0]:raise ValueError('invalid or reused action ticket')
        sample=pending[1];self.fresh(sample,now);values=validate_action(action)
        if any(not math.isclose(values[n],sample['action'][n],rel_tol=1e-7,abs_tol=1e-7) for n in ACTION_NAMES):
            raise ValueError('VR follower requires the leased leader action; arbitrary policy targets are unsupported')
        return {'stamp':sample['stamp'],'action':values}

    def clear(self):
        self.pending=None;self.latest=None
