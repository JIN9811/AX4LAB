"""Geometry for preview/planning only. No actuator interface."""
import numpy as np
from scipy.spatial.transform import Rotation

CAMERA_SERIALS = {'left': '262622274935', 'right': '262422272015'}

def fk(root, joints):
    poses={'world': np.eye(4)}
    pending=list(root.findall('joint'))
    while pending:
        rest=[]
        for j in pending:
            parent=j.find('parent').get('link')
            if parent not in poses:
                rest.append(j); continue
            t=np.eye(4); origin=j.find('origin')
            if origin is not None:
                t[:3,3]=np.fromstring(origin.get('xyz','0 0 0'),sep=' ')
                t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
            if j.get('type') in ('revolute','continuous','prismatic'):
                axis=np.fromstring(j.find('axis').get('xyz'),sep=' ')
                q=joints.get(j.get('name'),0.)
                if j.get('type')=='prismatic':t[:3,3]+=t[:3,:3]@axis*q
                else:t[:3,:3]=t[:3,:3]@Rotation.from_rotvec(axis*q).as_matrix()
            poses[j.find('child').get('link')]=poses[parent]@t
        if len(rest)==len(pending): raise ValueError('Disconnected URDF chain')
        pending=rest
    return poses

def grasp_targets(grasp, world_camera, approach):
    g=np.asarray(grasp);w=np.asarray(world_camera)
    if g.shape!=(17,) or w.shape!=(4,4) or not np.isfinite(g).all() or not np.isfinite(w).all():
        raise ValueError('Invalid grasp or camera transform')
    if not 0<approach<=.3:raise ValueError('Approach must be 0..0.3m')
    r=g[4:13].reshape(3,3)
    if not np.allclose(r.T@r,np.eye(3),atol=1e-4) or not np.isclose(np.linalg.det(r),1,atol=1e-4):
        raise ValueError('Invalid grasp rotation')
    t=np.eye(4);t[:3,:3]=r;t[:3,3]=g[13:16]
    # GraspNet's translation is behind its fingertip plane: API geometry ends
    # at local +X=depth. Official RS gripper_end is at its fingertip plane
    # (mesh maximum X ~= 0), so align tips rather than treating both origins alike.
    if not 0<g[3]<=.1:raise ValueError('Invalid GraspNet insertion depth')
    t[:3,3]+=r[:,0]*g[3]
    target=w@t
    pre=target.copy();pre[:3,3]-=target[:3,0]*approach
    return target,pre
