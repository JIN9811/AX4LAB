"""Lightweight placement wire mesh; never an output/printable geometry."""
import math
from .airless_parameters import resolved_parameters, effective_layout, free_core_radii
from utils.source_identity import attest_module_source
attest_module_source(__file__)


def layout_mesh(request):
    p=resolved_parameters(request)
    layout=effective_layout(request)
    inner,outer=p['inner_diameter_mm']/2,p['outer_diameter_mm']/2
    a,b=free_core_radii(p)
    if not inner < outer or b <= a:
        raise ValueError('Rings leave no free spoke core')
    n=layout['circumferential_count']; width=p['width_mm']
    points,lines=[],[]
    rotation=math.radians(p['phase_deg']+request['orientation_deg'][2])
    shear=math.tan(math.radians(p.get('cell_tilt_deg',0)))
    twist=math.radians(p.get('cell_twist_deg',0))

    def point(r,angle,z):
        angle+=rotation+shear*(r-a)/((inner+outer)/2)+twist*z/width
        return [r*math.cos(angle),r*math.sin(angle),z]

    def polyline(vertices):
        start=len(points)//3
        for xyz in vertices: points.extend(xyz)
        lines.extend([len(vertices),*range(start,len(points)//3)])

    def phases(periods,phase,lo,hi):
        return [lo,*[(k-phase)/periods for k in range(math.floor(periods*lo+phase)+1,
                    math.ceil(periods*hi+phase)) if lo < (k-phase)/periods < hi],hi]

    if 'radial_cells' in p:
        warped=phases(p['radial_cells'],p.get('radial_phase_deg',0)/360,0,1)
        bias=p.get('radial_cell_bias',0)
        def inverse(s):
            return s if abs(bias)<1e-12 else 2*s/(1+bias+math.sqrt((1+bias)**2-4*bias*s))
        radii=[a+(b-a)*inverse(s) for s in warped]
        zs=[width*t for t in phases(p['axial_cells'],p.get('axial_phase_deg',0)/360,-.5,.5)]
    else:
        # Non-TPMS families have distinct mapping equations. Show only their
        # envelope and rings; never present a refitted generic grid as cell data.
        radii=[a,b]; zs=[-width/2,width/2]
        n=4; shear=0; twist=0
    radii=sorted(set([inner,*radii,outer]))
    segments=max(64,n*4)
    for z in zs:
        for r in radii:
            polyline([point(r,2*math.pi*i/segments,z) for i in range(segments+1)])
        if 'radial_cells' in p:
            for j in range(n):
                polyline([point(a+(b-a)*i/32,2*math.pi*j/n,z) for i in range(33)])
    for r in radii:
        for j in range(n):
            polyline([point(r,2*math.pi*j/n,width*(i/16-.5)) for i in range(17)])
    if len(points)//3 > 100000:
        raise ValueError('Placement layout exceeds display budget')
    return dict(kind='placement_only' if 'radial_cells' in p else 'envelope_only',points=points,lines=lines,
                bounds_mm=[[-outer,-outer,-width/2],[outer,outer,width/2]])
