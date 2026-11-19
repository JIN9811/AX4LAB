"""Continuous centerline clearance against the exported planar section boundary."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import numpy as np


def segment_distances(segment, edges):
    """Exact 2D finite-segment distances, including crossings and collinearity."""
    a,b=segment
    c,d=edges[:,0],edges[:,1]
    v=b-a; w=d-c
    def distance(point, start, direction):
        t=np.clip(np.sum((point-start)*direction,axis=-1)/np.sum(direction*direction,axis=-1),0,1)
        return np.linalg.norm(point-start-t[...,None]*direction,axis=-1)
    result=np.minimum.reduce([distance(a,c,w),distance(b,c,w),
                              distance(c,a,v),distance(d,a,v)])
    def cross(x,y):
        return x[...,0]*y[...,1]-x[...,1]*y[...,0]
    denominator=cross(v,w)
    valid=denominator!=0
    t=np.zeros(len(edges));u=np.zeros(len(edges))
    np.divide(cross(c-a,w),denominator,out=t,where=valid)
    np.divide(cross(c-a,v),denominator,out=u,where=valid)
    result[valid & (t>=0) & (t<=1) & (u>=0) & (u<=1)]=0.
    return result


def wall_clearance(mesh, segments, radius, *, annular_clip=None):
    """Lower bound for every centerline point, not a point-sampling estimate.

    A clearance of r means each centerline's radius-r disk is inside the
    section (intersected with the declared annular envelope, if supplied).
    Thus an envelope cut is not mistaken for a transverse wall. This certifies
    capsule-based spoke width, not arbitrary medial-axis or physical thickness.
    """
    from matplotlib.path import Path
    from scipy.spatial import cKDTree
    segments=np.asarray(segments,float)
    if (segments.ndim!=3 or segments.shape[1:]!=(2,2) or
            not 0<len(segments)<=12000 or not np.isfinite(segments).all() or
            not np.isfinite(radius) or radius<=0):
        raise ValueError('Invalid planar wall constraints')
    lengths=np.linalg.norm(segments[:,1]-segments[:,0],axis=1)
    if np.any(lengths<=1e-12):
        raise ValueError('Degenerate planar wall centerline')
    section=mesh.section(plane_origin=[0,0,float(mesh.bounds[:,2].mean())],plane_normal=[0,0,1])
    if section is None:
        raise ValueError('Missing planar section for thickness verification')
    rings=[r[:,:2] for r in section.discrete]
    edges=np.concatenate([np.stack([r[:-1],r[1:]],axis=1) for r in rings])
    lengths_boundary=np.linalg.norm(edges[:,1]-edges[:,0],axis=1)
    edges=edges[lengths_boundary>1e-12]
    if not 0<len(edges)<=250000:
        raise ValueError('Planar wall verification boundary exceeds budget')
    # A path outside a closed polygon can have a large unsigned clearance.
    # Test containment as well; any exit between these points intersects an
    # edge, which the exact distance check below detects.
    points=np.concatenate([segments.reshape(-1,2),segments.mean(axis=1)])
    inside=np.zeros(len(points),bool)
    for ring in rings:
        inside ^= Path(ring).contains_points(points)
    if not inside.all():
        raise ValueError('Planar spoke centerline leaves the solid section')
    if annular_clip is not None:
        inner,outer,tolerance=annular_clip
        if not 0<inner<outer or not 0<tolerance<radius*.1:
            raise ValueError('Invalid planar annular clipping tolerance')
        radial=np.linalg.norm(edges,axis=2)
        # Ignore only boundary edges on the prescribed bore/outer cut. Every
        # internal cell-hole edge, including ring/spoke junctions, remains.
        domain_edge=(np.all(np.abs(radial-inner)<=tolerance,axis=1) |
                     np.all(np.abs(radial-outer)<=tolerance,axis=1))
        edges=edges[~domain_edge]
        if not len(edges):
            return radius*1.1
    half_boundary=np.linalg.norm(edges[:,1]-edges[:,0],axis=1).max()/2
    tree=cKDTree(edges.mean(axis=1))
    # Candidates outside this radius provably have clearance > this bound.
    limit=radius*1.1
    minimum=limit
    work=0
    for line,length in zip(segments,lengths):
        indices=tree.query_ball_point(line.mean(axis=0),length/2+half_boundary+limit)
        work+=len(indices)
        if work>10_000_000:
            raise ValueError('Planar wall verification exceeds work budget')
        if indices:
            minimum=min(minimum,float(segment_distances(line,edges[indices]).min()))
    return minimum
