"""Explicit boundaries for Seeed YOLO/OBB poses; no robot interfaces."""
import numpy as np


def clean_object_mask(world_points, mask, radius_m=.004, minimum_fraction=.9):
    """Reject detached depth returns before fusion, width and box estimation.

    Keep only an overwhelmingly dominant spatial component. Ambiguous separated
    objects are rejected, rather than shrinking a box to an arbitrary fragment.
    """
    from scipy.spatial import cKDTree
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    xyz=np.asarray(world_points,dtype=float);mask=np.asarray(mask,dtype=bool)
    if xyz.shape!=(*mask.shape,3):raise ValueError('Unaligned object mask')
    if not .001<=radius_m<=.01 or not .5<minimum_fraction<=1:raise ValueError('Invalid component limits')
    valid=mask&np.isfinite(xyz).all(axis=-1);points=xyz[valid]
    if len(points)<45:raise ValueError('Not enough object depth points')
    # Bound adjacency storage even for dense masks; each point has at most 16
    # local neighbours, with physical distance as the connectivity criterion.
    distances,indices=cKDTree(points).query(points,k=min(16,len(points)),distance_upper_bound=radius_m)
    rows=np.broadcast_to(np.arange(len(points))[:,None],indices.shape)
    edges=np.isfinite(distances)
    graph=coo_matrix((np.ones(int(edges.sum()),bool),(rows[edges],indices[edges])),shape=(len(points),len(points)))
    _,labels=connected_components(graph,directed=False)
    sizes=np.bincount(labels);keep=labels==sizes.argmax();count=int(keep.sum())
    if count<45 or count/len(points)<minimum_fraction:
        raise ValueError('No dominant connected specimen depth component')
    cleaned=np.zeros(mask.shape,bool);cleaned[valid]=keep
    return cleaned,dict(input_points=int(mask.sum()),retained_points=count,
        removed_points=int(mask.sum())-count,radius_m=radius_m,minimum_fraction=minimum_fraction)


def prepare_rgbd(rgb, xyz, mask, world_camera, region):
    rgb=np.asarray(rgb);xyz=np.asarray(xyz);mask=np.asarray(mask)
    w=np.asarray(world_camera,dtype=float)
    if rgb.ndim!=3 or rgb.shape[-1]!=3 or xyz.shape!=rgb.shape or mask.shape!=rgb.shape[:2]:
        raise ValueError('Expected aligned RGB-D image arrays')
    if w.shape!=(4,4) or not np.isfinite(w).all():raise ValueError('Invalid world-camera transform')
    world=xyz@w[:3,:3].T+w[:3,3]
    valid=mask.astype(bool)&np.isfinite(xyz).all(axis=-1)&(xyz[...,2]>.07)&(xyz[...,2]<.5)&region.contains(world)
    # Official estimate_grasp consumes millimetres; capture stores metres.
    # Excluding the table also excludes table returns through TPMS holes.
    depth=np.where(valid,xyz[...,2]*1000.,0.).astype(np.float32)
    return np.ascontiguousarray(rgb[...,::-1]),depth,valid


def world_targets(position, tcp_rotation, world_camera, pregrasp_offset_m=.08):
    p=np.asarray(position,dtype=float);r=np.asarray(tcp_rotation,dtype=float);w=np.asarray(world_camera,dtype=float)
    if p.shape!=(3,) or r.shape!=(3,3) or w.shape!=(4,4) or not all(np.isfinite(a).all() for a in (p,r,w)):
        raise ValueError('Invalid YOLO grasp pose')
    for rotation in (r,w[:3,:3]):
        if not np.allclose(rotation.T@rotation,np.eye(3),atol=1e-4) or not np.isclose(np.linalg.det(rotation),1.,atol=1e-4):
            raise ValueError('Invalid grasp rotation')
    if not 0<pregrasp_offset_m<=.3:raise ValueError('Invalid pregrasp distance')
    t=np.eye(4);t[:3,:3]=r;t[:3,3]=p
    target=w@t
    pre=target.copy();pre[:3,3]-=target[:3,0]*pregrasp_offset_m
    return target,pre


def display_grasp(confidence, width, tcp_rotation, position):
    """Legacy marker/width tuple only; zero depth means TCP is already at tips."""
    g=np.zeros(17);g[0]=confidence;g[1]=width;g[2]=.02
    g[4:13]=np.asarray(tcp_rotation).reshape(9);g[13:16]=position;g[16]=-1
    return g


def approach_candidates(target, object_points, pregrasp_offset_m=.08,
                        tilt_degrees=(0,15,-15,30,-30,45,-45), max_width_m=.08, *, region=None):
    """One detected point, measured OBB axes, bounded tabletop approaches.

    The official camera-ray pose is first. Alternatives use either projected
    OBB axis as the jaw axis, and tilt about that axis from table-normal down.
    Each jaw envelope is remeasured from the selected object's world points;
    the long edge must never inherit the official short-edge width.
    """
    t=np.asarray(target,dtype=float);points=np.asarray(object_points,dtype=float)
    if t.shape!=(4,4) or not np.isfinite(t).all() or not np.allclose(t[3],[0,0,0,1]):raise ValueError('Invalid TCP transform')
    world_targets(t[:3,3],t[:3,:3],np.eye(4),pregrasp_offset_m)
    if points.ndim!=2 or points.shape[1]!=3 or len(points)<45 or not np.isfinite(points).all():
        raise ValueError('At least 45 finite object points required')
    angles=np.asarray(tilt_degrees,dtype=float)
    if angles.ndim!=1 or not len(angles) or not np.isfinite(angles).all() or np.any(abs(angles)>45):
        raise ValueError('Tabletop tilt must be within 45 degrees')
    if not 0<max_width_m<=.08:raise ValueError('Invalid maximum jaw width')
    options=[]
    def add(rotation,edge,tilt,flipped):
        if rotation[2,0]>=-1e-6:return
        if any(np.allclose(c['target'][:3,:3],rotation,atol=1e-6) for c in options):return
        width=2*float(np.max(abs((points-t[:3,3])@rotation[:,1])))
        if not 0<width<=max_width_m:return
        goal=t.copy();goal[:3,:3]=rotation
        pre=goal.copy();pre[:3,3]-=rotation[:,0]*pregrasp_offset_m
        if region is not None and not region.approach_clear(goal,pre):return
        options.append(dict(target=goal,pre=pre,width_m=width,edge=edge,tilt_deg=tilt,flipped=flipped))
    flip=np.diag([1.,-1.,-1.])
    for swapped in (False,True):add(t[:3,:3]@(flip if swapped else np.eye(3)),'official',None,swapped)
    y=t[:3,1].copy();y[2]=0
    if np.linalg.norm(y)<1e-6:return options
    y/=np.linalg.norm(y)
    for edge,jaw in [('short',y),('long',np.cross([0.,0.,1.],y))]:
        x=np.array([0.,0.,-1.]);base=np.column_stack([x,jaw,np.cross(x,jaw)])
        for angle in angles:
            a=np.deg2rad(angle);c,s=np.cos(a),np.sin(a)
            rotation=base@np.array([[c,0,s],[0,1,0],[-s,0,c]])
            for swapped in (False,True):add(rotation@(flip if swapped else np.eye(3)),edge,float(angle),swapped)
    return options
