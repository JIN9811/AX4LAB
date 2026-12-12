"""CAD object geometry → metric collision envelope and fingertip TCP candidates.

No ROS or motor interfaces. Object axes may be permuted by shape symmetry;
world-up selects the exposed face, not a presumed model Z axis.
"""
import numpy as np
from .yolo_grasp import world_targets
from .bimanual_reorient import finger_positions


def table_supported_pose(object_world,mesh_bounds_m,tolerance_m=.001,table_z=0.):
    """Correct a small tabletop overlap, retaining numerical contact clearance.

    Preserve XY, rotation and CAD size. This bounded correction is shared by
    rendering, collision geometry and grasp targets; raw inference is retained.
    """
    if not np.isfinite([tolerance_m,table_z]).all() or not 0<=tolerance_m<=.005:
        raise ValueError('Invalid table penetration tolerance')
    geometry=model_geometry(object_world,mesh_bounds_m,margin_m=0.)
    t=np.array(geometry['object_world'])
    bottom=float(np.min(np.array(geometry['corners_world'])[:,2]))
    gap=bottom-table_z
    if gap < -tolerance_m-1e-12:
        raise ValueError(f'CAD table penetration {-gap*1000:.3f} mm exceeds tolerance {tolerance_m*1000:.3f} mm')
    original_z=float(t[2,3])
    # A nextafter step at exact contact is insufficient: ROS quaternion
    # conversion orthogonalizes float32-derived inference rotations, changing
    # box corner heights by nanometres. Keep 1 micrometre of numerical clearance
    # for that conversion/FCL, shared by the CAD, collision box and grasp poses.
    clearance_m=1e-6
    if gap<clearance_m:
        t[2,3]+=clearance_m-gap
    return t,dict(raw_bottom_m=bottom,table_z_m=table_z,tolerance_m=tolerance_m,
                  numerical_clearance_m=clearance_m,translation_z_m=float(t[2,3]-original_z))


def model_geometry(object_world, mesh_bounds_m, margin_m=.001, table_z=None):
    t=np.asarray(object_world,dtype=float);b=np.asarray(mesh_bounds_m,dtype=float)
    if t.shape!=(4,4) or not np.isfinite(t).all() or not np.allclose(t[3],[0,0,0,1]):
        raise ValueError('Invalid object transform')
    world_targets(t[:3,3],t[:3,:3],np.eye(4))
    if b.shape!=(2,3) or not np.isfinite(b).all() or np.any(b[1]-b[0]<=.001) or np.any(b[1]-b[0]>.15):
        raise ValueError('Mesh bounds must be finite metres, 1–150 mm per axis')
    if not np.isfinite(margin_m) or not 0<=margin_m<=.005:raise ValueError('Invalid CAD margin')
    box=t.copy();box[:3,3]=t[:3,:3]@b.mean(0)+t[:3,3]
    corners=np.array([[x,y,z] for x in b[:,0] for y in b[:,1] for z in b[:,2]])
    corners=corners@t[:3,:3].T+t[:3,3]
    if table_z is not None:
        gap=float(corners[:,2].min())-float(table_z)
        if not np.isfinite(gap) or gap<0:raise ValueError('CAD model penetrates registered table')
        # Reduce padding, never translate the estimated object or shrink the CAD.
        margin_m=min(margin_m,max(0.,gap-.00002)/float(abs(t[2,:3]).sum()))
    return dict(object_world=t.tolist(),mesh_bounds_m=b.tolist(),box_world=box.tolist(),
                dimensions_m=(b[1]-b[0]+2*margin_m).tolist(),corners_world=corners.tolist(),margin_m=margin_m)


def supported_geometry(raw,bounds,region,tolerance_m,margin_m,bottom_range_m):
    """Place CAD in the registered world support frame and validate its footprint."""
    world,support=table_supported_pose(raw,bounds,tolerance_m=tolerance_m,table_z=region.z)
    geometry=model_geometry(world,bounds,margin_m=margin_m,table_z=region.z)
    center=np.asarray(geometry['box_world'])[:3,3]
    corners=np.asarray(geometry['corners_world'])
    if not region.contains(center):
        raise ValueError('Model centre outside search region')
    if region.surface is not None and not region.contains_xy(corners).all():
        raise ValueError('CAD footprint extends beyond selected support')
    bottom=float(corners[:,2].min())-region.z
    if not bottom_range_m[0]<=bottom<=bottom_range_m[1]:
        raise ValueError('CAD bottom inconsistent with registered support')
    if region.ceiling is not None and corners[:,2].max()>=region.z+region.ceiling:
        raise ValueError('CAD intersects upper surface')
    return world,support,geometry


def model_candidates(object_world,mesh_bounds_m,pregrasp_offset_m=.08,
                     tilt_degrees=(0,15,-15,30,-30,45,-45),max_width_m=.08,*,region=None):
    g=model_geometry(object_world,mesh_bounds_m);box=np.array(g['box_world'])
    corners=np.array(g['corners_world']);r=box[:3,:3]
    angles=np.asarray(tilt_degrees,dtype=float)
    if angles.ndim!=1 or not len(angles) or not np.isfinite(angles).all() or np.any(abs(angles)>45):
        raise ValueError('Approach tilts must be within 45 degrees')
    if not 0<pregrasp_offset_m<=.3 or not 0<max_width_m<=.08:raise ValueError('Invalid approach/jaw limit')
    up_axis=int(np.argmax(abs(r[2,:])));up=r[:,up_axis]*np.sign(r[2,up_axis]);options=[]
    for jaw_axis in range(3):
        if jaw_axis==up_axis:continue
        x=-up;y=r[:,jaw_axis];base=np.column_stack([x,y,np.cross(x,y)])
        for angle in angles:
            c,s=np.cos(np.deg2rad(angle)),np.sin(np.deg2rad(angle))
            tilted=base@np.array([[c,0,s],[0,1,0],[-s,0,c]])
            for flipped in (False,True):
                rotation=tilted@(np.diag([1.,-1.,-1.]) if flipped else np.eye(3))
                if rotation[2,0]>=-1e-6:continue
                width=2*float(np.max(abs((corners-box[:3,3])@rotation[:,1])))
                if width>max_width_m:continue
                # RS jaws travel asymmetrically. Center the gap at the expected
                # contact width on the specimen, not the fixed fingertip TCP.
                left,right=finger_positions(width);jaw_center_offset=(right-left)/2
                tcp_position=box[:3,3]-rotation[:,1]*jaw_center_offset
                target,pre=world_targets(tcp_position,rotation,np.eye(4),pregrasp_offset_m)
                if region is not None and not region.approach_clear(target,pre):continue
                options.append(dict(target=target.tolist(),pre=pre.tolist(),width_m=width,
                    jaw_axis=jaw_axis,up_axis=up_axis,tilt_deg=float(angle),flipped=flipped,
                    jaw_center_offset_m=float(jaw_center_offset)))
    return options


def validate_depth_fit(result,min_coverage=.8,max_median_mm=3.):
    """Explicit local acceptance criteria, not network score/probability.

    Silhouette IoU alone penalizes a valid occluded mesh. Require enough of the
    *observed instance* to agree with rendered depth instead. This is not an
    independent hand-eye calibration or guarantee about hidden geometry.
    With max_median_mm=None, residuals remain diagnostics/ranking data and do
    not impose a second numerical acceptance threshold.
    """
    coverage=result.get('target_depth_coverage_within_5mm',float('nan'))
    residual=result.get('overlapping_depth_residual_mm')
    if not np.isfinite(coverage) or not min_coverage<=coverage<=1:
        raise ValueError('FoundationPose observed-depth coverage is insufficient')
    if residual is None or len(residual)!=3 or not np.isfinite(residual).all() or residual[0]<0:
        raise ValueError('FoundationPose depth residual is invalid/unavailable')
    if max_median_mm is not None and residual[0]>max_median_mm:
        raise ValueError('FoundationPose median depth residual is too large/unavailable')


def load_result(path,capture):
    """Reject stale/cross-capture poses and inconsistent derived geometry."""
    import json,hashlib
    from pathlib import Path
    result=json.loads(Path(path).read_text());capture=Path(capture).resolve()
    if not result.get('accepted') or Path(result['capture']).resolve()!=capture:
        raise ValueError('Accepted FoundationPose result for this capture required')
    for file,key,label in [('rgbd.npz','rgbd_sha256','capture'),('registered-metadata.json','metadata_sha256','registration')]:
        if hashlib.sha256((capture/file).read_bytes()).hexdigest()!=result[key]:raise ValueError('FoundationPose '+label+' changed')
    validate_depth_fit(result,**result['config']['depth_fit'])
    expected=model_geometry(result['object_world'],result['mesh_bounds_m'],result['geometry']['margin_m'])
    for key in ('box_world','dimensions_m','corners_world'):
        if not np.allclose(expected[key],result['geometry'][key],atol=1e-9):raise ValueError('FoundationPose geometry inconsistent with object pose')
    return result
