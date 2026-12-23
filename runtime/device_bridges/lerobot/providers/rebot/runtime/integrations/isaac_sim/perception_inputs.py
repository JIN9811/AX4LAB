"""Explicitly simulated feedback and optical RGB-D for the existing observer."""
import math
import numpy as np
from rebot_vr_mock.gripper_coordinates import finger_to_motor


def deproject(depth, intrinsics):
    k=np.asarray(intrinsics,dtype=float).reshape(3,3)
    if not np.isfinite(k).all() or min(k[0,0],k[1,1]) <= 0:
        raise ValueError('Invalid camera intrinsics')
    depth=np.asarray(depth,dtype=np.float32)
    if depth.ndim != 2: raise ValueError('Expected optical depth image')
    y,x=np.indices(depth.shape)
    valid=np.isfinite(depth) & (depth>=.07) & (depth<=.5)
    z=np.where(np.isfinite(depth),depth,0.)
    xyz=np.stack(((x-k[0,2])*z/k[0,0],(y-k[1,2])*z/k[1,1],z),axis=-1).astype(np.float32)
    return xyz,valid


def feedback(source, now):
    if (source.get('simulation') is not True or source.get('domain') != 75
            or not 0 <= now-source.get('timestamp',0) < .75):
        raise ValueError('Fresh isolated PhysX feedback required')
    q=dict(source['joints']);raw={}
    for side in ('left','right'):
        arm=[q[f'{side}_joint{i}'] for i in range(1,7)]
        fingers=[q[f'{side}_gripper_joint{i}'] for i in (1,2)]
        if not all(math.isfinite(v) for v in arm+fingers):
            raise ValueError('Nonfinite physics feedback')
        raw[side]=arm+[finger_to_motor(side,sum(fingers)/2)]
    status=dict(source,raw=raw,side_schema='operator_left_right_v2',
                gravity_ready=bool(source['enabled']),
                tracking={s:s+'_arm' in source['active'] for s in ('left','right')})
    return status,q
