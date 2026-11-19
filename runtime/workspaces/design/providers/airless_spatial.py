"""Shared periodic beam graphs mapped into bounded cylindrical arrays."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

from functools import lru_cache
import itertools
import math
import numpy as np
from .strut import cell_graph, unique_segments, union_distance
from .airless_parameters import resolved_parameters, attachment_radii, free_core_radii, effective_layout
from .airless_junctions import join_fields


def preflight(request):
    p=resolved_parameters(request)
    a,b=free_core_radii(p)
    if b<=a:
        raise ValueError('Rings leave insufficient spatial core')
    pitch=min(2*math.pi*a/p['circumferential_repeats'],(b-a)/p['radial_cells'],p['width_mm']/p['axial_cells'])
    if p['strut_diameter_mm'] >= pitch/2:
        raise ValueError('Spatial strut diameter must be below half the smallest cell pitch')
    mapped_segments(request)


def sampling_shape(request):
    p=resolved_parameters(request)
    features=[p['strut_diameter_mm']/4]
    features += [p[k+'_ring_thickness_mm']/3 for k in ('inner','outer') if p[k+'_ring']]
    spacing=min(*features,max(request['specimen_size_mm'])/(request['resolution']-1))
    return tuple(math.ceil(extent/spacing)+1 for extent in request['specimen_size_mm'])


def mapped_segments(request):
    return _segments(request['geometry_id'].removeprefix('airless_'),tuple(sorted(resolved_parameters(request).items())))


def describe_parameters(request):
    p=resolved_parameters(request)
    result=effective_layout(request)
    a,b=attachment_radii(p,free_end_clearance=p['strut_diameter_mm']/2)
    result['radial_pitch_mm']=(b-a)/p['radial_cells']
    result['radial_pitch_basis']='graph ring-midpoint anchors (free ends inset by beam radius)'
    return result


def layout_mesh(request):
    segments=mapped_segments(request)
    points=segments.reshape(-1,3)
    angle=math.radians(request['orientation_deg'][2])
    rotation=np.array([[math.cos(angle),-math.sin(angle),0],[math.sin(angle),math.cos(angle),0],[0,0,1]])
    points=points@rotation.T
    lines=np.column_stack((np.full(len(segments),2),np.arange(len(segments))*2,np.arange(len(segments))*2+1))
    return dict(kind='placement_only',points=points.ravel().tolist(),lines=lines.ravel().tolist(),
                bounds_mm=[points.min(axis=0).tolist(),points.max(axis=0).tolist()])


@lru_cache(maxsize=8)
def _segments(family,items):
    p=dict(items)
    n,nr,nz=(p[k] for k in ('circumferential_repeats','radial_cells','axial_cells'))
    graph=cell_graph(family)
    if n*nr*nz*len(graph)>6000:
        raise ValueError('Spatial graph exceeds cell-edge budget')
    a,b=attachment_radii(p,free_end_clearance=p['strut_diameter_mm']/2)
    reference=(p['inner_diameter_mm']+p['outer_diameter_mm'])/4
    tilt=math.tan(math.radians(p.get('cell_tilt_deg',0)))
    twist=math.radians(p.get('cell_twist_deg',0))
    # At most diameter/16 radial sagitta per chord; bound twist/shear travel too.
    travel=2*math.pi/n+abs(tilt)*(b-a)/nr/reference+abs(twist)/nz
    pieces=max(2,math.ceil(travel/math.sqrt(p['strut_diameter_mm']/(2*b))))
    if n*nr*nz*len(graph)*pieces>12000:
        raise ValueError('Mapped spatial segments exceed numerical resource budget')
    segments=[]
    for offset in itertools.product(range(n),range(nr),range(nz)):
        for edge in graph:
            q=edge[0]+(edge[1]-edge[0])*np.linspace(0,1,pieces+1)[:,None]+offset
            r=a+(b-a)*q[:,1]/nr
            z=p['width_mm']*(q[:,2]/nz-.5)
            theta=2*math.pi*q[:,0]/n+math.radians(p['phase_deg'])+tilt*(r-a)/reference+twist*z/p['width_mm']
            xyz=np.column_stack((r*np.cos(theta),r*np.sin(theta),z))
            segments.extend(zip(xyz[:-1],xyz[1:]))
    return unique_segments(np.asarray(segments))


def generate_field(grid,request):
    p=resolved_parameters(request)
    segments=mapped_segments(request)
    # Each sequential smooth union can consume one blend-width of positive
    # support. Reserve both rings' support so a truncated far-positive value
    # cannot become a false junction, including when ring blend regions meet.
    support=p.get('joint_blend_mm',0)*(int(p['inner_ring'])+int(p['outer_ring']))
    field=union_distance(grid,segments,p['strut_diameter_mm']/2,request['orientation_deg'],
                         positive_support_mm=support)
    radial=np.hypot(grid['x'],grid['y'])
    inner,outer=p['inner_diameter_mm']/2,p['outer_diameter_mm']/2
    a,b=free_core_radii(p)
    if p['inner_ring']:
        field=join_fields(field,np.maximum(inner-radial,radial-a),p.get('joint_blend_mm',0))
    if p['outer_ring']:
        field=join_fields(field,np.maximum(b-radial,radial-outer),p.get('joint_blend_mm',0))
    field=np.maximum(field,np.maximum(inner-radial,radial-outer))
    return dict(field=field,units='mm',bounds_mm=grid['bounds_mm'],method='annular_graph_capsule_union',
                family=request['geometry_id'],design_dimension='3d',strut_diameter_mm=p['strut_diameter_mm'],
                regularize_ring_zero_level=True,
                joint_blend_mm=p.get('joint_blend_mm',0),joint_blend_definition='smooth field union, not a circular fillet',
                tiled_segment_count=len(segments),cell_edge_count=len(cell_graph(request['geometry_id'].removeprefix('airless_'))),
                effective_layout=describe_parameters(request),
                limitations='Chord-subdivided cylindrical graph; capsule unions, not structural or printed validation',
                validation=dict(ok=True,reject_reasons=[],status='bounded_spatial_graph'))
