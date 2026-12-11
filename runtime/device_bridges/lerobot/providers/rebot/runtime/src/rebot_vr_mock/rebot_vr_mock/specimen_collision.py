"""Minimum-area XY box of the observed specimen, with measured Z extent."""
import numpy as np
from scipy.spatial import ConvexHull,QhullError,cKDTree

def fit_specimen_box(points,margin=.001,*,remove_sparse=False):
    p=np.asarray(points,float)
    if p.ndim!=2 or p.shape[1]!=3 or len(p)<45 or not np.isfinite(p).all():raise ValueError('Not enough valid specimen points')
    if not 0<=margin<=.005:raise ValueError('Invalid collision margin')
    if np.any(np.ptp(p,axis=0)>.15):raise ValueError('Specimen cloud too large')
    if remove_sparse:
        # Match printer RGB-depth completion's existing local support rule.
        # It previously filtered only newly added pixels, leaving original
        # flying edge returns free to enlarge the collision/support box.
        distance,_=cKDTree(p).query(p,k=8)
        radius=np.clip(2*np.median(distance[:,-1]),.005,.008)
        dense=distance[:,-1]<=radius
        # Preserve genuinely sparse views; this only removes a small noise tail.
        if dense.sum()>=max(45,.9*len(p)):
            p=p[dense]
    try:h=p[ConvexHull(p[:,:2]).vertices,:2]
    except QhullError as exc:raise ValueError('Degenerate specimen footprint') from exc
    edges=np.roll(h,-1,axis=0)-h;best=None
    for a in np.unique(np.mod(np.arctan2(edges[:,1],edges[:,0]),np.pi/2)):
        c,s=np.cos(a),np.sin(a);r=np.array([[c,-s,0],[s,c,0],[0,0,1.]])
        local=p@r;lo,hi=local.min(0),local.max(0);area=float(np.prod((hi-lo)[:2]))
        if best is None or area<best[0]:best=(area,r,lo,hi)
    _,r,lo,hi=best;dims=hi-lo+2*margin
    if np.any(dims<.002) or np.any(dims>.15):raise ValueError('Invalid specimen extent')
    t=np.eye(4);t[:3,:3]=r;t[:3,3]=r@((lo+hi)/2)
    return t,dims
