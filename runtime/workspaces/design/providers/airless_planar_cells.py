"""Independent rolled rhombus and alternating tangential-node wall families.

Geometry is defined in an unwrapped reference-radius plane, not a mechanical
model. Circular nodes become radially distorted after rolling.
"""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math
import numpy as np


def cell_layout(family, p, a, b):
    reference = (a+b)/2
    columns = p['circumferential_repeats']*(2 if family=='antitetrachiral' else 1)
    pitch = 2*math.pi*reference/columns
    if family=='rhombus':
        height = pitch/math.tan(math.radians(p['rhombus_angle_deg']/2))*p['cell_radial_scale']
        altitude = pitch*height/(2*math.hypot(pitch/2,height/2))
        if p['spoke_thickness_mm'] >= .75*altitude*min(1,a/reference):
            raise ValueError('Rhombus walls leave insufficient open pore')
    else:
        height = p['radial_pitch_mm']
        radius, wall = p['node_radius_mm'], p['node_wall_width_mm']
        ligament = p['ligament_width_mm']
        if wall >= radius or ligament >= radius or 2*radius+max(wall,ligament) >= .8*min(pitch,height):
            raise ValueError('Node radius/wall/ligament leaves intersecting or overdense nodes')
        # For shortest angular separations <= pi, cylindrical chord distance
        # is >= min(1, 2*a/(pi*reference)) times unwrapped distance. Using the
        # smallest retained radius is conservative even for complete inner
        # nodes. Unwrapped pore checks alone miss their tangential compression.
        compression=min(1.,2*a/(math.pi*reference))
        widest=max(wall,ligament)
        # Account for node polygon sagitta, rolling-chord interpolation error
        # and the planar wall-floor compensation cap (0.05*minimum wall).
        rolling_error=widest/40
        center_clearance=compression*(radius-wall/40)-rolling_error
        node_gap=compression*(min(pitch,height)-2*radius)-2*rolling_error
        if center_clearance<=.55*widest or node_gap<=1.1*widest:
            raise ValueError('Rolled node opening or inter-node gap is insufficient after cylindrical compression')
    rows = (b-a)/height
    if b<=a or height<=0 or rows>16 or columns*(math.ceil(rows)+3)>1500:
        raise ValueError('Planar cell layout exceeds segment resource budget')
    return dict(reference_radius_mm=reference,circumferential_pitch_mm=pitch,
                radial_pitch_mm=height,radial_rows=rows,periodic_columns=columns,
                coordinate_system='unwrapped_reference_radius; radial clipping without refitting',
                **({'effective_rhombus_angle_deg':math.degrees(2*math.atan(pitch/height))}
                   if family=='rhombus' else {'angular_period_nodes':2}))


def reference_segments(family,p,a,b):
    """One diamond or a complete 2×2 alternating-node reference period."""
    layout=cell_layout(family,p,a,b)
    pitch,height=layout['circumferential_pitch_mm'],layout['radial_pitch_mm']
    if family=='rhombus':
        vertices=np.array([[-pitch/2,0],[0,height/2],[pitch/2,0],[0,-height/2],[-pitch/2,0]])
        return [(start,end,p['spoke_thickness_mm']) for start,end in zip(vertices[:-1],vertices[1:])]
    return [edge for col in range(2) for row in range(2)
            for edge in _node_segments(p,col,row,pitch,height)]


def _node_segments(p,col,row,pitch,height):
    center=np.array([col*pitch,row*height]); radius=p['node_radius_mm']
    # Chord sagitta is <= node-wall / 40. Capsules retain circular end joins.
    pieces=max(24,math.ceil(math.pi/math.acos(1-min(.5,p['node_wall_width_mm']/(40*radius)))))
    angles=np.linspace(0,2*math.pi,pieces+1)
    ring=center+radius*np.column_stack((np.cos(angles),np.sin(angles)))
    result=[(a,b,p['node_wall_width_mm']) for a,b in zip(ring[:-1],ring[1:])]
    sign=(-1)**(col+row)
    # External common tangents, alternating above/below and left/right.
    # Neighboring nodes have opposite handed attachment patterns.
    first=center+[0,sign*radius]
    second=center+[-sign*radius,0]
    result.extend([(first,first+[pitch,0],p['ligament_width_mm']),
                   (second,second+[0,height],p['ligament_width_mm'])])
    return result


def _rolled_edge(first,last,width,p,a,b,reference):
    delta=last-first; height=b-a
    lo,hi=0.,1.
    if abs(delta[1])<1e-12:
        if not 0<=first[1]<=height: return []
    else:
        ends=sorted((-first[1]/delta[1],(height-first[1])/delta[1]))
        lo,hi=max(0.,ends[0]),min(1.,ends[1])
        if hi<=lo: return []
    angular=delta[0]/reference
    curvature=2*abs(delta[1]*angular)+b*angular*angular
    pieces=max(1,math.ceil((hi-lo)*math.sqrt(curvature/(8*(width/40)))))
    uv=first+np.linspace(lo,hi,pieces+1)[:,None]*delta
    theta=uv[:,0]/reference+math.radians(p['phase_deg'])
    r=a+uv[:,1]
    points=np.column_stack((r*np.cos(theta),r*np.sin(theta)))
    return [(start,end,width) for start,end in zip(points[:-1],points[1:])]


def cell_segments(family,p,a,b,*,with_widths=False):
    layout=cell_layout(family,p,a,b)
    pitch,height=layout['circumferential_pitch_mm'],layout['radial_pitch_mm']
    result=[]
    if family=='rhombus':
        reference=reference_segments(family,p,a,b)
        for col in range(2*p['circumferential_repeats']):
            for row in range(-1,math.ceil(layout['radial_rows'])+2):
                shift=np.array([col*pitch/2,height*(row+.5*(col%2))])
                for first,last,width in reference:
                    result.extend(_rolled_edge(first+shift,last+shift,width,p,a,b,layout['reference_radius_mm']))
    else:
        for col in range(layout['periodic_columns']):
            for row in range(-1,math.ceil(layout['radial_rows'])+1):
                for first,last,width in _node_segments(p,col,row,pitch,height):
                    result.extend(_rolled_edge(first,last,width,p,a,b,layout['reference_radius_mm']))
    if len(result)>12000:
        raise ValueError('Planar cell segment resource budget exceeded')
    base=p['spoke_thickness_mm']
    return [(a,b,width/base) if with_widths else (a,b) for a,b,width in result]
