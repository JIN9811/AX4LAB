"""Local tabletop registration shared by specimen clouds and grasp poses.

Only table normal/height are observed. XY at the ROI center is retained; this
does not estimate the unobservable in-plane translation or yaw / full hand-eye.
"""
import copy
import numpy as np

METHOD='table_plane_rigid_v1'
SURFACE_METHOD='surface_plane_rigid_v1'

def plane_alignment(normal,offset,anchor_xy,*,support_z=0.):
    """Reuse an observed plane without fitting/capturing it a second time."""
    normal=np.asarray(normal,float);xy=np.asarray(anchor_xy,float)
    if (normal.shape!=(3,) or xy.shape!=(2,) or not np.isfinite(normal).all()
            or not np.isfinite(xy).all() or not np.isfinite([offset,support_z]).all()
            or np.linalg.norm(normal)<1e-9):
        raise ValueError('Invalid support plane')
    length=np.linalg.norm(normal);normal=normal/length;offset=float(offset)/length
    if normal[2]<0:normal=-normal;offset=-offset
    if normal[2]<np.cos(np.deg2rad(8)):raise ValueError('Support plane tilt exceeds registration range')
    height=-(normal[:2]@xy+offset)/normal[2]
    v=np.cross(normal,[0.,0.,1.]);k=np.array([[0,-v[2],v[1]],[v[2],0,-v[0]],[-v[1],v[0],0]])
    rotation=np.eye(3)+k+k@k/(1+normal[2])
    anchor=np.r_[xy,height];transform=np.eye(4);transform[:3,:3]=rotation
    transform[:3,3]=np.r_[xy,support_z]-rotation@anchor
    return transform

def fit_table_alignment(points,anchor_xy,*,support_z=0.,height_tolerance=.05,minimum_span=.08):
    p=np.asarray(points,float);xy=np.asarray(anchor_xy,float)
    if p.ndim!=2 or p.shape[1]!=3 or xy.shape!=(2,) or not np.isfinite(xy).all():
        raise ValueError('Invalid table geometry')
    if not np.isfinite([support_z,height_tolerance,minimum_span]).all() or min(height_tolerance,minimum_span)<=0:
        raise ValueError('Invalid support registration limits')
    p=p[np.isfinite(p).all(1)]
    if len(p)<300:raise ValueError('Not enough table points')
    rng=np.random.default_rng(42)
    if len(p)>5000:p=p[rng.choice(len(p),5000,replace=False)]
    best=None
    for _ in range(200):
        a,b,c=p[rng.choice(len(p),3,replace=False)]
        normal=np.cross(b-a,c-a);length=np.linalg.norm(normal)
        if length<1e-10:continue
        normal/=length
        if normal[2]<0:normal=-normal
        if normal[2]<np.cos(np.deg2rad(8)):continue
        offset=-normal@a;height=-(normal[:2]@xy+offset)/normal[2]
        if abs(height-support_z)>height_tolerance:continue
        mask=abs(p@normal+offset)<=.002
        score=int(mask.sum())
        if best is None or score>best[0]:best=(score,mask)
    if best is None or best[0]<300 or best[0]/len(p)<.55:
        raise ValueError('No dominant tabletop within registration limits')
    mask=best[1]
    for _ in range(3):
        selected=p[mask];center=selected.mean(0)
        _,_,vh=np.linalg.svd(selected-center,full_matrices=False)
        normal=vh[-1]
        if normal[2]<0:normal=-normal
        offset=-normal@center;mask=abs(p@normal+offset)<=.002
        if mask.sum()<300:raise ValueError('Unstable table plane')
    selected=p[mask];height=-(normal[:2]@xy+offset)/normal[2]
    tilt=float(np.degrees(np.arccos(np.clip(normal[2],-1,1))))
    rmse=float(np.sqrt(np.mean((selected@normal+offset)**2)))
    if (abs(height-support_z)>height_tolerance or tilt>8 or rmse>.0015 or mask.mean()<.55
            or np.min(np.ptp(selected[:,:2],axis=0))<minimum_span
            or np.linalg.eigvalsh(np.cov(selected[:,:2].T))[0]<.0003*(minimum_span/.08)**2):
        raise ValueError('Insufficient table coverage or unreliable plane')
    # Minimal rotation maps the measured normal onto +Z. Rotate around a point
    # on the fitted plane at ROI center, keeping that point's nominal X/Y.
    transform=plane_alignment(normal,offset,xy,support_z=support_z)
    report=dict(method=METHOD,plane_normal=normal.tolist(),plane_offset_m=float(offset),
                height_at_anchor_m=float(height),support_z_m=float(support_z),tilt_deg=tilt,rmse_m=rmse,
                inlier_fraction=float(mask.mean()),sample_count=len(p),inlier_count=int(mask.sum()),
                anchor_xy=xy.tolist(),world_correction=transform.tolist(),
                observed_dof=['height','roll','pitch'],unobserved_dof=['x','y','yaw'])
    return transform,report

def register_capture(xyz,rgb,valid,metadata,region,*,platen_rim=False):
    if 'table_registration' in metadata:raise ValueError('Capture already table registered')
    xyz=np.asarray(xyz,float);rgb=np.asarray(rgb,float);valid=np.asarray(valid,bool)
    w=np.asarray(metadata['world_camera'],float)
    if (xyz.ndim!=3 or xyz.shape[-1]!=3 or rgb.shape!=xyz.shape or valid.shape!=xyz.shape[:2]
            or w.shape!=(4,4) or not np.isfinite(w).all()
            or not np.allclose(w[3],[0,0,0,1])
            or not np.allclose(w[:3,:3].T@w[:3,:3],np.eye(3),atol=1e-6)
            or not np.isclose(np.linalg.det(w[:3,:3]),1.)):
        raise ValueError('Invalid capture or nominal camera transform')
    world=xyz@w[:3,:3].T+w[:3,3]
    red=(rgb[...,0]>60)&(rgb[...,0]>1.35*rgb[...,1])&(rgb[...,0]>1.25*rgb[...,2])
    tolerance=.05
    minimum_span=.08
    if region.surface is None:
        # Historic dragged windows can be 50 mm wide. Estimate their supporting
        # table using a larger neighbourhood to retain the registration baseline.
        half_extent=max(region.size/2,.075)
        local=(world[...,:2]-[region.x,region.y])@region.rotation()
        footprint=(abs(local)<=half_extent).all(2)
    else:
        footprint=region.contains_xy(world)
        minimum_span=min(minimum_span,.60*min(region.dimensions))
        if region.ceiling is not None:
            if region.ceiling<=.006:
                raise ValueError('Insufficient open space above support')
            # Cannot identify the lower platen if nominal wrist bias is large
            # enough for it to be confused with the upper contact surface.
            tolerance=min(tolerance,region.ceiling/2)
    usable=(valid&np.isfinite(world).all(2)&np.isfinite(rgb).all(2)&~red&footprint
            &(abs(world[...,2]-region.z)<tolerance+.03))
    if platen_rim:
        if region.surface != 'utm_platen' or not region.circle:
            raise ValueError('Expected the registered round UTM platen')
        # Validate the wrist transform against the exposed support only. The
        # centre is occupied and the outer bevel does not represent the face.
        radius=min(region.dimensions)/2
        distance=np.linalg.norm(world[...,:2]-[region.x,region.y],axis=-1)
        tolerance=min(.015,tolerance)
        # The projected specimen can overlap the nominal annulus before
        # wrist alignment. Keep the same foreground exclusion as the desk.
        ring=(valid&np.isfinite(world).all(2)&np.isfinite(rgb).all(2)
              &(distance>radius*2/3)&(distance<radius*.9)
              &(abs(world[...,2]-region.z)<tolerance))
        usable=ring&~red
    correction,report=fit_table_alignment(world[usable],[region.x,region.y],support_z=region.z,
                                          height_tolerance=tolerance,minimum_span=minimum_span)
    if region.surface is not None:
        report.update(method=SURFACE_METHOD,surface=region.surface,region=region.dump())
    if platen_rim:
        report.update(reference='utm_platen_rim',excluded_foreground_points=int((ring&red).sum()))
    result=copy.deepcopy(metadata)
    result['nominal_world_camera']=w.tolist();result['world_camera']=(correction@w).tolist()
    result['table_registration']=report
    result['calibrated']=False  # A plane is not a complete hand-eye calibration.
    return result
