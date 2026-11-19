"""Bounded volume-weighted band calibration for the free annular TPMS core."""
from functools import lru_cache
import math
import numpy as np
from .airless_parameters import warp_fraction
from .tpms import nodal
from utils.source_identity import attest_module_source
attest_module_source(__file__)


def coordinates(p, radial, theta, z, a, b):
    s=(radial-a)/(b-a)
    angle=(theta-math.radians(p['phase_deg'])
           -math.tan(math.radians(p.get('cell_tilt_deg',0)))*(radial-a)/((p['inner_diameter_mm']+p['outer_diameter_mm'])/4)
           -math.radians(p.get('cell_twist_deg',0))*z/p['width_mm'])
    return (p['circumferential_repeats']*angle,
            2*np.pi*p['radial_cells']*warp_fraction(s,p.get('radial_cell_bias',0))+math.radians(p.get('radial_phase_deg',0)),
            2*np.pi*p['axial_cells']*z/p['width_mm']+math.radians(p.get('axial_phase_deg',0)))


def band_scale(p, radial, z, a, b):
    s=(radial-a)/(b-a)
    return ((1+p.get('radial_band_gradient',0)*(2*np.clip(s,0,1)-1))*
            (1+p.get('axial_band_gradient',0)*np.clip(2*z/p['width_mm'],-1,1)))


def density(p, family, a, b, representation='cylindrical_sheet'):
    if representation.startswith('network_'):
        if p.get('density_mode', 'level') == 'level':
            return dict(mode='level', level=p.get('level_offset',0))
        return dict(_solve(tuple(sorted(p.items())),family,a,b,representation))
    if p.get('density_mode') == 'wall_thickness':
        return dict(mode='wall_thickness', target_wall_thickness_mm=p['wall_thickness_mm'])
    if p.get('density_mode','band') == 'band':
        return dict(mode='band',half_band=p['iso_half_band'])
    return dict(_solve(tuple(sorted(p.items())),family,a,b))


@lru_cache(maxsize=16)
def _solve(items, family, a, b, representation='cylindrical_sheet'):
    p=dict(items)
    # Midpoint samples uniform in annular volume (r^2, theta, z), not r.
    # Non-commensurate quadrature sizes avoid angular aliasing with integer AC.
    nr=max(65,math.ceil(p['radial_cells']*16)+1)
    nt=max(129,p['circumferential_repeats']*8+1)
    nz=max(65,math.ceil(p['axial_cells']*16)+1)
    rad=np.sqrt(a*a+(np.arange(nr)+.5)/nr*(b*b-a*a))[:,None,None]
    theta=(2*np.pi*(np.arange(nt)+.5)/nt)[None,:,None]
    z=(p['width_mm']*((np.arange(nz)+.5)/nz-.5))[None,None,:]
    values=nodal(family,*coordinates(p,rad,theta,z,a,b))
    if representation.startswith('network_'):
        target=p['target_volume_fraction']
        positive=representation == 'network_positive'
        level=float(np.quantile(values,1-target if positive else target))
        achieved=float(np.mean(values>=level if positive else values<=level))
        return dict(mode='volume_fraction',target=target,level=level,
                    sampled_achieved=achieved,basis='annular_spoke_core_excluding_rings',
                    method='equal_volume_midpoint_quantile',sample_count=int(values.size))
    required=np.abs(values-p.get('level_offset',0))
    required/=band_scale(p,rad,z,a,b)
    target=p['target_volume_fraction']
    half_band=float(np.quantile(required,target))
    achieved=float(np.mean(required<=half_band))
    return dict(mode='volume_fraction',target=target,half_band=half_band,
                sampled_achieved=achieved,basis='annular_spoke_core_excluding_rings',
                method='equal_volume_midpoint_quantile',sample_count=int(required.size))
