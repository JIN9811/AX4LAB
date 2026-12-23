"""Measured held-object centres; no motor IO or CAD face renumbering."""
import numpy as np
from .bimanual_reorient import rigid


def observation_pose(raw,bounds,*,held,tolerance_m):
    if held:return rigid(raw).copy(),{'applied':False,'mode':'held'}
    from .foundation_grasp import table_supported_pose
    return table_supported_pose(raw,bounds,tolerance_m=tolerance_m)


def measured_center_update(prior,result,max_shift_m=.04):
    prior=rigid(prior)
    if result.get('held') is not True:raise ValueError('Held-object observation required')
    coverage=float(result['target_depth_coverage_within_5mm'])
    residual=np.asarray(result['overlapping_depth_residual_mm'],float)
    if not np.isfinite(coverage) or coverage<.5 or residual.size!=3 or not np.isfinite(residual).all() or residual[0]>3.:
        raise ValueError('Held-object RGB-D fit insufficient')
    pose=rigid(result['object_world']);bounds=np.asarray(result['mesh_bounds_m'],float)
    if bounds.shape!=(2,3) or not np.isfinite(bounds).all() or np.any(bounds[1]<=bounds[0]):raise ValueError('Invalid CAD bounds')
    center=pose[:3,:3]@bounds.mean(0)+pose[:3,3];delta=center-prior[:3,3]
    if np.linalg.norm(delta)>max_shift_m:raise ValueError('Observed centre exceeds local correction range')
    updated=prior.copy();updated[:3,3]=center
    return updated,delta
