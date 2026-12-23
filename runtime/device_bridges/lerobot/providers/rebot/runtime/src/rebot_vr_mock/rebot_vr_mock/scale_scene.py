"""Scale placement geometry; metres, table world frame. No robot commands."""
import math
import numpy as np

def validated_pose(x,y,yaw,z=0.):
    values=np.array([x,y,yaw,z],float)
    if not np.isfinite(values).all():raise ValueError('Nonfinite scale pose')
    if abs(z)>.005:raise ValueError('Scale must stand on tabletop (world Z=0)')
    c,s=math.cos(yaw),math.sin(yaw)
    t=np.eye(4);t[:2,:2]=[[c,-s],[s,c]];t[:3,3]=[x,y,z]
    corners=np.array([[a,b,0,1] for a in [-.135,.135] for b in [-.095,.095]])@t.T
    if (corners[:,0]<0).any() or (corners[:,0]>.9).any() or (abs(corners[:,1])>.45).any():raise ValueError('Scale footprint extends outside table')
    return t

def localization_pose(msg,now):
    if msg.header.frame_id!='world':raise ValueError('Expected world coordinates')
    age=now-(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9)
    if not 0<=age<=1.:raise ValueError('Stale localization')
    cov=np.asarray(msg.pose.covariance).reshape(6,6)
    if not np.isfinite(cov).all() or not np.allclose(cov,cov.T) or np.linalg.eigvalsh(cov).min()<-1e-12:raise ValueError('Invalid covariance')
    diagonal=cov.diagonal()
    if (diagonal<=0).any() or (diagonal[:3]>.005**2).any() or (diagonal[3:]>math.radians(5)**2).any():raise ValueError('Localization uncertainty missing or too large')
    p=msg.pose.pose;q=p.orientation
    from scipy.spatial.transform import Rotation
    v=np.array([q.x,q.y,q.z,q.w]);norm=np.linalg.norm(v)
    if abs(norm-1)>.001:raise ValueError('Invalid quaternion')
    roll,pitch,yaw=Rotation.from_quat(v).as_euler('xyz')
    if max(abs(roll),abs(pitch))>math.radians(3):raise ValueError('Scale tilted; tabletop assumption invalid')
    return validated_pose(p.position.x,p.position.y,yaw,p.position.z)
