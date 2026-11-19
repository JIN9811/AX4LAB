"""Two clipped planar-cell zones with an explicit annular or axial joining band."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math
import numpy as np
from .airless import _planar_segments, _planar_distance
from .airless_parameters import attachment_radii
from .airless_junctions import join_fields


def zones(p):
    a,b=attachment_radii(p)
    radial=p['assembly_mode']=='radial'
    low,high=(a,b) if radial else (-p['width_mm']/2,p['width_mm']/2)
    split=low+(high-low)*p['split_fraction']
    return a,b,split,[(low,split),(split,high)]


def zone_parameters(p,index):
    suffix='a' if index==0 else 'b'
    family=p[f'zone_{suffix}_family']
    q=dict(p,spoke_thickness_mm=p[f'zone_{suffix}_wall_mm'],
           phase_deg=p['phase_deg']+(p['zone_b_phase_deg'] if index else 0),
           cell_angle_deg=-30 if family=='reentrant' else 30,
           wall_length_ratio=2 if family=='reentrant' else 1)
    # Half-band overlap gives explicit finite connection without refitting cells.
    a,b,split,_=zones(p)
    if p['assembly_mode']=='radial':
        root,tip=(a,split) if index==0 else (split,b)
        q.update(inner_diameter_mm=2*root,outer_diameter_mm=2*tip,
                 inner_ring=False,outer_ring=False)
        # _planar_segments normally reserves free-end capsule clearance. Expand
        # synthetic zone envelopes so the intended anchors remain root/tip.
        q['inner_diameter_mm']-=q['spoke_thickness_mm']
        q['outer_diameter_mm']+=q['spoke_thickness_mm']
    else:
        q['width_mm']=p['width_mm']*(p['split_fraction'] if index==0 else 1-p['split_fraction'])
    return family,q


def preflight(request):
    from .airless import preflight as planar_preflight
    p=request['parameters']; a,b,split,limits=zones(p)
    if b-a<=max(p['zone_a_wall_mm'],p['zone_b_wall_mm']):
        raise ValueError('Rings leave insufficient radial zone gap')
    if p['joining_band_mm']>=2*min(high-low for low,high in limits):
        raise ValueError('Joining band consumes an assembly zone')
    for i in (0,1):
        family,q=zone_parameters(p,i)
        planar_preflight(dict(request,geometry_id='airless_'+family,parameters=q))


def sampling_shape(request):
    p=request['parameters']
    features=[p['zone_a_wall_mm'],p['zone_b_wall_mm'],p['joining_band_mm']]
    features.extend(p[k+'_ring_thickness_mm'] for k in ('inner','outer') if p[k+'_ring'])
    spacing=min(min(features)/3,max(request['specimen_size_mm'])/(request['resolution']-1))
    return tuple(math.ceil(extent/spacing)+1 for extent in request['specimen_size_mm'])


def describe_parameters(request):
    p=request['parameters']; a,b,split,limits=zones(p)
    return dict(assembly_mode=p['assembly_mode'],split_coordinate_mm=split,
                joining_band_mm=p['joining_band_mm'],zone_families=[p['zone_a_family'],p['zone_b_family']],
                zone_bounds_mm=[list(bounds) for bounds in limits],
                zone_b_phase_deg=p['zone_b_phase_deg'],circumferential_count=p['circumferential_repeats'],
                reference_radius_mm=(a+b)/2,angular_pitch_deg=360/p['circumferential_repeats'],
                attachment_basis='ring midpoint; zones meet at joining-band midplane')


def generate_field(grid,request):
    preflight(request)
    p=request['parameters']; a,b,split,limits=zones(p)
    expected=[extent/(count-1) for extent,count in zip(request['specimen_size_mm'],sampling_shape(request))]
    if any(actual>limit*(1+1e-10) for actual,limit in zip(grid['spacing_mm'],expected)):
        raise ValueError('Sampling grid does not resolve the assembly features')
    x,y,z=grid['x'],grid['y'],grid['z']; r=np.hypot(x,y)
    coordinate=r if p['assembly_mode']=='radial' else z
    field=np.full(grid['shape'],np.inf)
    for index,(low,high) in enumerate(limits):
        family,q=zone_parameters(p,index)
        segments,ratios=_planar_segments(family,q,with_widths=True)
        section=_planar_distance(x[:,:,0],y[:,:,0],segments,q['spoke_thickness_mm']/2,
                                ratios=ratios,positive_support_mm=2*p['joint_blend_mm'])
        local=np.broadcast_to(section[:,:,None],grid['shape'])
        # Keep cell material on its own side of the split. The solid band joins
        # both zones; it is not a blend or a metadata-only connection.
        local=np.maximum(local,np.maximum(low-coordinate,coordinate-high))
        field=np.minimum(field,local)
    band=np.abs(coordinate-split)-p['joining_band_mm']/2
    if p['assembly_mode']=='axial': band=np.maximum(band,np.maximum(a-r,r-b))
    field=np.minimum(field,band)
    inner,outer=p['inner_diameter_mm']/2,p['outer_diameter_mm']/2
    if p['inner_ring']:
        field=join_fields(field,np.maximum(inner-r,r-inner-p['inner_ring_thickness_mm']),p['joint_blend_mm'])
    if p['outer_ring']:
        field=join_fields(field,np.maximum(outer-p['outer_ring_thickness_mm']-r,r-outer),p['joint_blend_mm'])
    field=np.maximum(field,np.maximum(inner-r,r-outer))
    return dict(field=field,units='mm',bounds_mm=grid['bounds_mm'],design_dimension='3d',
                family='layered',method='two_planar_cell_zones_with_explicit_joining_band',
                effective_layout=describe_parameters(request),regularize_ring_zero_level=True,
                validation=dict(ok=True,reject_reasons=[],status='bounded_feature_sampling'))


def layout_mesh(request):
    p=request['parameters']; a,b,split,limits=zones(p)
    outer=p['outer_diameter_mm']/2; width=p['width_mm']
    radii=[p['inner_diameter_mm']/2,a,b,outer]
    zs=[-width/2,width/2]
    if p['assembly_mode']=='radial': radii.extend([split-p['joining_band_mm']/2,split,split+p['joining_band_mm']/2])
    else: zs.extend([split-p['joining_band_mm']/2,split,split+p['joining_band_mm']/2])
    points=[]; lines=[]
    for z in sorted(set(zs)):
        for radius in sorted(set(radii)):
            start=len(points)
            points.extend([[radius*math.cos(t),radius*math.sin(t),z] for t in np.linspace(0,2*math.pi,65)])
            lines.extend([65,*range(start,start+65)])
    return dict(kind='labelled_assembly',label='Zone A / Zone B; three middle outlines delimit the joining band',
                zone_labels=[p['zone_a_family'],p['zone_b_family']],points=np.asarray(points).ravel().tolist(),
                lines=lines,bounds_mm=[[-outer,-outer,-width/2],[outer,outer,width/2]])
