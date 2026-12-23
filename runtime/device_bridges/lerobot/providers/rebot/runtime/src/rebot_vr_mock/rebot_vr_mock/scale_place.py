"""Relative table-to-pan placement, retaining the grasped object's orientation.

The specimen starts resting on world Z=0. Its depth-cloud lower Z is not a
measured bottom: camera extrinsic bias and occlusion make that unsuitable for
placement height. Only world-Z yaw is allowed so table-to-pan height transfers.
"""
import math
import numpy as np

def place_targets(pick_tcp,points,pan,yaw):
    pick=np.asarray(pick_tcp,float);p=np.asarray(points,float);pan=np.asarray(pan,float)
    if pick.shape!=(4,4) or p.ndim!=2 or p.shape[1]!=3 or len(p)<4 or pan.shape!=(3,):raise ValueError('Invalid placement geometry')
    if not all(np.isfinite(x).all() for x in (pick,p,pan)) or not math.isfinite(yaw):raise ValueError('Nonfinite placement geometry')
    r=pick[:3,:3]
    if not np.allclose(r.T@r,np.eye(3),atol=1e-5) or not np.isclose(np.linalg.det(r),1.,atol=1e-5) or not np.allclose(pick[3],[0,0,0,1]):raise ValueError('Nonrigid pick transform')
    if not .05<=pan[2]<=.15:raise ValueError('Unexpected pan height')
    lo,hi=p.min(0),p.max(0);center=(lo+hi)/2
    # Bounding rectangle corners must fit 65 mm pan radius with 10 mm margin.
    if np.linalg.norm((hi-lo)[:2]/2)+.003>.055:raise ValueError('Specimen footprint does not fit pan')
    c,s=math.cos(yaw),math.sin(yaw);rz=np.array([[c,-s,0],[s,c,0],[0,0,1.]])
    final=pick.copy();final[:3,:3]=rz@r
    final[:3,3]=rz@(pick[:3,3]-center)+np.r_[pan[:2],center[2]+pan[2]+.004]
    pre=final.copy();pre[2,3]+=.055
    return final,pre


def release_geometry(pick_tcp,actual_tcp,points,pan):
    # Validate the transforms and footprint using the same production geometry.
    place_targets(pick_tcp,points,pan,0.)
    place_targets(actual_tcp,points,pan,0.)
    p=np.asarray(points,float);pan=np.asarray(pan,float)
    lo,hi=p.min(0),p.max(0)
    bottom=np.array([[x,y,0.] for x in (lo[0]-.003,hi[0]+.003) for y in (lo[1]-.003,hi[1]+.003)])
    change=np.asarray(actual_tcp)@np.linalg.inv(np.asarray(pick_tcp))
    moved=bottom@change[:3,:3].T+change[:3,3]
    gaps=moved[:,2]-pan[2]
    if gaps.min()<.001 or gaps.max()>.010:raise ValueError('Measured specimen bottom lacks safe pan clearance')
    radius=np.linalg.norm(moved[:,:2]-pan[:2],axis=1).max()
    if radius>.055:raise ValueError('Measured specimen footprint outside pan margin')
    return dict(minimum_gap_m=float(gaps.min()),maximum_gap_m=float(gaps.max()),footprint_radius_m=float(radius))
