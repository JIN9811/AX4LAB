"""Local physical-space sheet projection with bounded normal-ray evidence.

This is a numerical distance approximation to the mapped nodal surface, not a
global exact SDF and not a measurement of printed walls or ring junctions.
"""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

from functools import lru_cache
import math
import numpy as np
from .tpms import nodal, gradient
from .airless_density import coordinates
from .airless_parameters import resolved_parameters, free_core_radii


def value_gradient(name,p,xyz,a,b):
    x,y,z=xyz
    r=np.maximum(np.hypot(x,y),1e-9)
    q=coordinates(p,r,np.arctan2(y,x),z,a,b)
    value=nodal(name,*q)-p.get('level_offset',0)
    g=gradient(name,*q)
    n=p['circumferential_repeats']
    reference=(p['inner_diameter_mm']+p['outer_diameter_mm'])/4
    dr=(-g[0]*n*math.tan(math.radians(p.get('cell_tilt_deg',0)))/reference
        +g[1]*2*np.pi*p['radial_cells']/(b-a))
    dt=g[0]*n/r
    dz=(-g[0]*n*math.radians(p.get('cell_twist_deg',0))/p['width_mm']
        +g[2]*2*np.pi*p['axial_cells']/p['width_mm'])
    return value,np.array([dr*x/r-dt*y/r,dr*y/r+dt*x/r,dz])


def _project(name,p,xyz,a,b,iterations=9):
    q=xyz.copy()
    for _ in range(iterations):
        value,g=value_gradient(name,p,q,a,b)
        norm=np.maximum(np.sum(g*g,axis=0),1e-18)
        step=np.clip(value/norm,-1/np.sqrt(norm),1/np.sqrt(norm))
        q-=g*step
    return q


def _distance(name,p,xyz,a,b):
    q=_project(name,p,xyz,a,b)
    for _ in range(3):
        _,g=value_gradient(name,p,q,a,b)
        delta=q-xyz
        tangent=delta-g*np.sum(delta*g,axis=0)/np.maximum(np.sum(g*g,axis=0),1e-18)
        q=_project(name,p,q-.7*tangent,a,b,iterations=3)
    value,_=value_gradient(name,p,q,a,b)
    return np.where(np.abs(value)<1e-7,np.linalg.norm(q-xyz,axis=0),p['width_mm'])


def wall_distance(name,p,xyz,a,b):
    shape=xyz.shape[1:]
    xyz=xyz.reshape(3,-1)
    result=np.empty(xyz.shape[1])
    for start in range(0,len(result),16384):
        result[start:start+16384]=_distance(name,p,xyz[:,start:start+16384],a,b)
    return result.reshape(shape)


def wall_calibration(request):
    from .airless_tpms import _family
    return dict(_calibrate(_family(request),tuple(sorted(resolved_parameters(request).items()))))


@lru_cache(maxsize=16)
def _calibrate(name,items):
    p=dict(items);a,b=free_core_radii(p);wall=p['wall_thickness_mm']
    if name not in ('schwarz_p','gyroid'):
        raise ValueError('Physical wall calibration currently supports Primitive and Gyroid only')
    if any(abs(p.get(k,0))>1e-12 for k in ('radial_cell_bias','radial_band_gradient','axial_band_gradient')):
        raise ValueError('Physical wall mode requires uniform band and radial cell-size grading')
    pitch=min(2*np.pi*a/p['circumferential_repeats'],(b-a)/p['radial_cells'],p['width_mm']/p['axial_cells'])
    if wall>.12*pitch:
        raise ValueError('Physical wall exceeds calibrated thin-sheet range (0.12 minimum pitch)')
    rng=np.random.default_rng(1703)
    r=np.sqrt(rng.uniform(a*a,b*b,128));theta=rng.uniform(-np.pi,np.pi,128)
    xyz=np.array([r*np.cos(theta),r*np.sin(theta),rng.uniform(-p['width_mm']/2,p['width_mm']/2,128)])
    q=_project(name,p,xyz,a,b,iterations=20)
    f,g=value_gradient(name,p,q,a,b);norm=np.linalg.norm(g,axis=0)
    valid=(np.abs(f)<1e-8)&(norm>1e-5)&(np.hypot(q[0],q[1])>a+wall)&(np.hypot(q[0],q[1])<b-wall)&(np.abs(q[2])<p['width_mm']/2-wall)
    q=q[:,valid];normal=g[:,valid]/norm[valid]
    if q.shape[1]<32:
        raise ValueError('Physical wall calibration has insufficient interior normal rays')
    widths=[]
    for sign in (-1,1):
        lo=np.zeros(q.shape[1]);hi=np.full(q.shape[1],wall)
        for _ in range(18):
            mid=(lo+hi)/2
            outside=_distance(name,p,q+sign*normal*mid,a,b)>=wall/2
            hi=np.where(outside,mid,hi);lo=np.where(outside,lo,mid)
        widths.append((lo+hi)/2)
    error=float(np.max(np.abs(widths[0]+widths[1]-wall)))
    if error>.05*wall:
        raise ValueError('Physical normal-ray wall calibration exceeds five percent target error')
    return dict(target_wall_thickness_mm=wall,normal_rays=int(q.shape[1]),max_width_error_mm=error,
                method='Cartesian normal-flow and closest-point stationarity iterations',
                limitations='Local sampled normal rays only; excludes ring junctions, face crops, critical points and printed walls')
