"""Display-only transform for an scan-fitted scanned specimen bound."""
import numpy as np

def attached_cloud(points, target, object_in_link, object_in_world=None):
    points=np.asarray(points,dtype=float);mask=np.asarray(target,dtype=bool)
    if points.ndim!=2 or points.shape[1]!=3 or len(mask)!=len(points) or not mask.any():
        raise ValueError('Missing specimen cloud')
    center=(points[mask].min(axis=0)+points[mask].max(axis=0))/2
    t=np.asarray(object_in_link,dtype=float)
    if t.shape!=(4,4) or not np.isfinite(t).all():raise ValueError('Invalid attached transform')
    if object_in_world is None:return (points[mask]-center)@t[:3,:3].T+t[:3,3]
    world=np.asarray(object_in_world,float)
    if world.shape!=(4,4) or not np.isfinite(world).all():raise ValueError('Invalid source object transform')
    change=t@np.linalg.inv(world)
    return points[mask]@change[:3,:3].T+change[:3,3]
