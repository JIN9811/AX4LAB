"""Generalized periodic hexagons in a reference-radius unwrapped plane."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math
import numpy as np
from workspaces.fields import normalize_fields
from .airless_parameters import warp_fraction, attachment_radii


def migrate_parameters(supplied, fields, defaults):
    """Preserve legacy row count using the current ring attachment convention."""
    if not isinstance(supplied, dict) or 'radial_rows' not in supplied:
        return supplied
    rows = supplied['radial_rows']
    if type(rows) is not int or not 1 <= rows <= 8:
        raise ValueError('Legacy radial_rows must be an integer in [1, 8]')
    if {'cell_angle_deg', 'wall_length_ratio'} & supplied.keys():
        raise ValueError('Legacy radial_rows conflicts with explicit cell angle/length ratio')
    p = normalize_fields(fields, defaults, {k:v for k,v in supplied.items() if k != 'radial_rows'})
    a,b = attachment_radii(p,free_end_clearance=p['spoke_thickness_mm']/2)
    if b <= a:
        raise ValueError('Diameters/rings leave insufficient radial spoke gap')
    h = 2*math.pi*((a+b)/2)/(3*p['circumferential_repeats'])
    l = math.hypot(h/2, (b-a)/(2*rows))
    p.update(cell_angle_deg=math.degrees(math.atan2(h/2, (b-a)/(2*rows))), wall_length_ratio=h/l)
    return p


def cell_layout(p, a, b):
    """Angle is measured from the radial direction; h is the tangential wall."""
    angle = math.radians(p['cell_angle_deg'])
    ratio, count = p['wall_length_ratio'], p['circumferential_repeats']
    if ratio <= 2*abs(math.sin(angle)) and angle < 0:
        raise ValueError('Cell wall length ratio allows reentrant self-intersection')
    reference = (a+b)/2
    l = 2*math.pi*reference/(2*count*(ratio+math.sin(angle)))
    h = ratio*l
    pitch = 2*l*math.cos(angle)*p.get('cell_radial_scale',1)
    if pitch <= 0 or b-a <= 0:
        raise ValueError('Cell pitch and annular gap must be positive')
    rows = (b-a)/pitch
    if rows > 16 or 2*count*(math.ceil(rows)+3)*24 > 60000:
        raise ValueError('Cell layout exceeds planar segment resource budget')
    # Thick walls may merge; coarse pitch is not proof of a closed pore.
    # Preserve row-fitted designs and let final mesh validation decide validity.
    return dict(reference_inclined_wall_length_mm=l,
                inclined_wall_length_mm=math.hypot(l*math.sin(angle),pitch/2), tangential_wall_length_mm=h,
                radial_pitch_mm=pitch, radial_rows=rows, reference_radius_mm=reference,
                cell_angle_deg=p['cell_angle_deg'], wall_length_ratio=ratio,
                coordinate_system='unwrapped_reference_radius; radial clipping without refitting')


def cell_segments(p, a, b, *, with_widths=False):
    layout = cell_layout(p, a, b)
    l, h = layout['reference_inclined_wall_length_mm'], layout['tangential_wall_length_mm']
    angle, reference = math.radians(p['cell_angle_deg']), layout['reference_radius_mm']
    dx, dy = l*math.sin(angle), l*math.cos(angle)*p.get('cell_radial_scale',1)
    vertices = np.array([[h/2+dx,0], [h/2,dy], [-h/2,dy], [-h/2-dx,0],
                         [-h/2,-dy], [h/2,-dy], [h/2+dx,0]])
    height, pitch = b-a, layout['radial_pitch_mm']
    phase = math.radians(p['phase_deg'])
    tilt = math.tan(math.radians(p.get('cell_tilt_deg',0)))
    result = []
    for col in range(2*p['circumferential_repeats']):
        for row in range(-2, math.ceil(layout['radial_rows'])+2):
            points = vertices + [col*(h+dx), pitch*(row+.5*(col%2)+p.get('cell_radial_phase',0))]
            for first,last in zip(points[:-1],points[1:]):
                delta = last-first
                lo,hi = 0.,1.
                if abs(delta[1]) < 1e-12:
                    if not 0 <= first[1] <= height: continue
                else:
                    ends = sorted((-first[1]/delta[1], (height-first[1])/delta[1]))
                    lo,hi = max(0.,ends[0]), min(1.,ends[1])
                    if hi <= lo: continue
                # Bound the rolling-chord error relative to the wall width.
                angular_rate = (delta[0]+tilt*delta[1])/reference
                bias=p.get('radial_cell_bias',0)
                min_wall=p['spoke_thickness_mm']*min(1,p.get('tangential_wall_ratio',1))*(1-abs(p.get('wall_radial_gradient',0)))
                # Linear interpolation error <= max|p''| * dt²/8.
                # Include radial acceleration and mixed radial/angular terms,
                # not just the curvature of a constant-radius circular arc.
                curvature=(2*abs(bias)*delta[1]**2/height
                           +2*abs(delta[1])*(1+abs(bias))*abs(angular_rate)
                           +b*angular_rate**2)
                pieces = max(4,math.ceil((hi-lo)*math.sqrt(curvature/(8*(min_wall/20)))))
                uv = first + np.linspace(lo,hi,pieces+1)[:,None]*delta
                theta = (uv[:,0]+tilt*uv[:,1])/reference + phase
                r = a+height*warp_fraction(uv[:,1]/height,p.get('radial_cell_bias',0))
                rolled = np.column_stack((r*np.cos(theta),r*np.sin(theta)))
                ratio=p.get('tangential_wall_ratio',1) if abs(delta[1])<1e-12 else 1
                result.extend((first,last,ratio) if with_widths else (first,last)
                              for first,last in zip(rolled[:-1],rolled[1:]))
    return result
