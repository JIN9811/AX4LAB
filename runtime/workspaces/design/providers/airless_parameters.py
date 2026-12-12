"""Shared, deterministic annular placement; requested inputs remain immutable."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)
import math


def free_core_radii(p):
    """Physical ring faces; these bound the core used for volume fraction."""
    return (p['inner_diameter_mm']/2 + (p['inner_ring_thickness_mm'] if p['inner_ring'] else 0),
            p['outer_diameter_mm']/2 - (p['outer_ring_thickness_mm'] if p['outer_ring'] else 0))


def attachment_radii(p, *, free_end_clearance=0):
    """Embed each attachment in its own ring midpoint, independently of wall width.

    Capsule endpoints can extend beyond the centerline anchors. This is an
    attachment-depth convention, not a claim about minimum joint strength.
    """
    return (p['inner_diameter_mm']/2 + (p['inner_ring_thickness_mm']/2 if p['inner_ring'] else free_end_clearance),
            p['outer_diameter_mm']/2 - (p['outer_ring_thickness_mm']/2 if p['outer_ring'] else free_end_clearance))


def reference_radius(p):
    radius=(p['inner_diameter_mm']+p['outer_diameter_mm'])/4
    if 'cell_angle_deg' in p:
        a,b=attachment_radii(p,free_end_clearance=p['spoke_thickness_mm']/2)
        radius=(a+b)/2
    return radius


def resolved_parameters(request):
    p = dict(request['parameters'])
    if 'axial_bays' in p and p['width_mm'] <= p['strut_diameter_mm']:
        raise ValueError('Crossed struts require width above the strut diameter for positive axial pitch')
    if 'node_wall_width_mm' in p:
        p['spoke_thickness_mm']=min(p['node_wall_width_mm'],p['ligament_width_mm'])
    if p.get('placement_mode') == 'cylindrical_cells':
        a,b=free_core_radii(p)
        span=b-a
        p['circumferential_repeats']=p['arc_count']
        p['radial_cells']=span/p['cell_radius_mm']
        p['axial_cells']=p['width_mm']/p['cell_height_mm']
        if not 0 < p['radial_cells'] <= 8 or not 0 < p['axial_cells'] <= 8:
            raise ValueError('CH / CR must leave a positive spoke span and at most 8 periods per axis')
        return p
    if p.get('placement_mode', 'counts') != 'cell_size':
        return p
    reference = reference_radius(p)
    def count(extent, pitch, minimum, maximum, label):
        value = math.floor(extent/pitch+.5)
        if not minimum <= value <= maximum:
            raise ValueError(f'{label} target cell size requires {value} repeats; supported range is {minimum}–{maximum}')
        return value
    key = 'circumferential_repeats' if 'circumferential_repeats' in p else 'spoke_count'
    p[key] = count(2*math.pi*reference,p['circumferential_cell_size_mm'],4,64,'Circumferential')
    if 'radial_cells' in p:
        a,b=free_core_radii(p)
        span=b-a
        p['radial_cells']=count(span,p['radial_cell_size_mm'],1,8,'Radial')
        p['axial_cells']=count(p['width_mm'],p['axial_cell_size_mm'],1,8,'Axial')
    if 'axial_bays' in p:
        p['axial_bays']=count(p['width_mm']-p['strut_diameter_mm'],p['axial_cell_size_mm'],1,6,'Axial')
    return p


def effective_layout(request):
    p=resolved_parameters(request)
    reference=reference_radius(p)
    n=p.get('circumferential_repeats',p.get('spoke_count'))
    result=dict(placement_mode=p.get('placement_mode','counts'),reference_radius_mm=reference,
                circumferential_count=n,circumferential_pitch_mm=2*math.pi*reference/n,
                angular_pitch_deg=360/n, pattern_rotation_deg=p['phase_deg'])
    result.update(inner_overlap_mm=p['inner_ring_thickness_mm']/2 if p['inner_ring'] else 0,
                  outer_overlap_mm=p['outer_ring_thickness_mm']/2 if p['outer_ring'] else 0,
                  attachment_basis='ring_midpoint; capsule endpoints include their round caps')
    if 'radial_cells' in p:
        a,b=free_core_radii(p)
        span=b-a
        result.update(radial_count=p['radial_cells'],axial_count=p['axial_cells'],
                      radial_pitch_mm=span/p['radial_cells'],axial_pitch_mm=p['width_mm']/p['axial_cells'])
    elif 'axial_bays' in p:
        result.update(axial_count=p['axial_bays'],axial_pitch_mm=(p['width_mm']-p['strut_diameter_mm'])/p['axial_bays'])
    elif 'cell_angle_deg' in p:
        from .airless_cells import cell_layout
        a,b=attachment_radii(p,free_end_clearance=p['spoke_thickness_mm']/2)
        cell=cell_layout(p,a,b)
        result.update(radial_pitch_mm=cell['radial_pitch_mm'],radial_rows=cell['radial_rows'],
                      inclined_wall_length_mm=cell['inclined_wall_length_mm'],
                      tangential_wall_length_mm=cell['tangential_wall_length_mm'],
                      staggered_columns=2*n)
    elif request['geometry_id'] in ('airless_rhombus','airless_antitetrachiral'):
        from .airless_planar_cells import cell_layout
        a,b=attachment_radii(p,free_end_clearance=p['spoke_thickness_mm']/2)
        result.update(cell_layout(request['geometry_id'].removeprefix('airless_'),p,a,b))
    if 'cell_tilt_deg' in p: result['cell_tilt_deg']=p['cell_tilt_deg']
    return result


def warp_fraction(t,bias):
    """Monotone endpoint-preserving radial/twist warp for |bias| < 1."""
    return t+bias*t*(1-t)
