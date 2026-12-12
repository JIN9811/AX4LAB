"""Bounded volume-weighted band calibration for the free annular TPMS core."""
from functools import lru_cache
import math
import numpy as np
from .airless_junctions import join_fields
from .airless_parameters import attachment_radii, warp_fraction
from .tpms import nodal
from utils.source_identity import attest_module_source
attest_module_source(__file__)


# Conservative per-phase partial derivative bounds from the shared equations.
PARTIAL_BOUNDS = dict(schwarz_p=1, gyroid=2, schwarz_d=math.sqrt(2), iwp=6,
                      neovius=7, fischer_koch_s=4)


def phase_rates(p, a, b):
    """Angular, radial and axial phase-rate bounds (radians/mm)."""
    n = p['circumferential_repeats']
    inner, outer = p['inner_diameter_mm']/2, p['outer_diameter_mm']/2
    reference = (inner + outer)/2
    shear = abs(math.tan(math.radians(p.get('cell_tilt_deg', 0))))
    twist = abs(math.radians(p.get('cell_twist_deg', 0)))
    return (n/inner,
            n*shear/reference + 2*math.pi*p['radial_cells']*(1+abs(p.get('radial_cell_bias', 0)))/(b-a),
            (n*twist + 2*math.pi*p['axial_cells'])/p['width_mm'])


def gradient_bound(p, family, a, b):
    return math.sqrt(sum(v*v for v in phase_rates(p, a, b))) * PARTIAL_BOUNDS[family]


def attach_rings(field, p, radial, a, b):
    """Same clipped, mm-scaled join for calibration and the generated field."""
    inner, outer = p['inner_diameter_mm']/2, p['outer_diameter_mm']/2
    root, tip = attachment_radii(p)
    field = np.maximum(field, np.maximum(root-radial, radial-tip))
    if p['inner_ring']:
        field = join_fields(field, np.maximum(inner-radial, radial-a), p.get('joint_blend_mm', 0))
    if p['outer_ring']:
        field = join_fields(field, np.maximum(b-radial, radial-outer), p.get('joint_blend_mm', 0))
    return np.maximum(field, np.maximum(inner-radial, radial-outer))


def _join_cutoff(p, rad, a, b):
    """Largest pre-join field (mm) occupied after blending, per radius.

    The smooth minimum is monotone in its first input. Invert it only on the
    radial vector, not on the whole 3D grid. Above twice the blend width even
    two successive joins cannot lower a positive field to zero unless the
    rings themselves already fill that radius, independent of the TPMS.
    """
    lo = np.zeros_like(rad)
    hi = np.full_like(rad, 2*p['joint_blend_mm'])
    always_solid = attach_rings(hi, p, rad, a, b) <= 0
    for _ in range(36):
        mid = (lo + hi)/2
        solid = attach_rings(mid, p, rad, a, b) <= 0
        lo = np.where(solid, mid, lo)
        hi = np.where(solid, hi, mid)
    return np.where(always_solid, np.inf, lo)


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
    target = p['target_volume_fraction']
    blended = p.get('joint_blend_mm', 0) > 0 and (p['inner_ring'] or p['outer_ring'])
    # Midpoint samples uniform in annular volume (r^2, theta, z), not r.
    # Keep the legacy nodes without joins. For joins, spend the extra samples
    # on the radial transition; the entire field repeats every 2π/AC.
    nr=max(129 if blended else 65,math.ceil(p['radial_cells']*16)+1)
    repeats = p['circumferential_repeats']
    nt=129 if blended else max(129,repeats*8+1)
    nz=max(65,math.ceil(p['axial_cells']*16)+1)
    rad=np.sqrt(a*a+(np.arange(nr)+.5)/nr*(b*b-a*a))[:,None,None]
    theta=(2*np.pi*(np.arange(nt)+.5)/nt)[None,:,None]
    if blended:
        theta /= repeats
    z=(p['width_mm']*((np.arange(nz)+.5)/nz-.5))[None,None,:]
    bound = gradient_bound(p, family, a, b)
    shift = 0.
    if blended:
        shift = _join_cutoff(p, rad, a, b)*bound
        if np.mean(np.isinf(shift)) >= target:
            raise ValueError('Core VF target unattainable: ring blends already fill the target volume')
    values=nodal(family,*coordinates(p,rad,theta,z,a,b))
    if representation.startswith('network_'):
        positive = representation == 'network_positive'
        level = float(np.quantile(values+shift if positive else values-shift,
                                  1-target if positive else target))
        solved = dict(level=level)
        field = (level-values if positive else values-level)/bound
    else:
        scale = band_scale(p, rad, z, a, b)
        offset = np.abs(values-p.get('level_offset', 0))
        half_band = float(np.quantile((offset-shift)/scale, target))
        if half_band <= 0:
            raise ValueError('Core VF target unattainable with a positive sheet band; reduce joint blend')
        solved = dict(half_band=half_band)
        field = (offset-half_band*scale)/bound
    pre_join = float(np.mean(field <= 0))
    if not pre_join:
        raise ValueError('Core VF target unattainable with a nonempty core; reduce joint blend')
    achieved = float(np.mean(attach_rings(field, p, rad, a, b) <= 0)) if blended else pre_join
    core = math.pi*(b*b-a*a)*p['width_mm']
    inner, outer = p['inner_diameter_mm']/2, p['outer_diameter_mm']/2
    rings = math.pi*((a*a-inner*inner)+(outer*outer-b*b))*p['width_mm']
    return dict(mode='volume_fraction', target=target, **solved,
                sampled_achieved=achieved, sampled_final_core=achieved, sampled_pre_join_core=pre_join,
                core_domain_volume_mm3=core, sampled_final_core_volume_mm3=core*achieved,
                ring_volume_mm3=rings, sampled_junction_added_volume_mm3=core*(achieved-pre_join),
                basis='annular_spoke_core_excluding_rings', method='equal_volume_midpoint_quantile',
                sample_count=int(values.size))
