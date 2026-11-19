"""Periodic cylindrical Fourier-nodal sheets; not constant-thickness offsets."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math
import numpy as np
from .tpms import nodal
from .airless_parameters import resolved_parameters, effective_layout, warp_fraction, attachment_radii, free_core_radii
from .airless_density import density, coordinates, band_scale
from .airless_junctions import join_fields

FAMILIES = dict(primitive='schwarz_p', gyroid='gyroid', diamond='schwarz_d',
                iwp='iwp', neovius='neovius', fischer_koch_s='fischer_koch_s')
# Conservative per-phase partial derivative bounds from the shared equations.
PARTIAL_BOUNDS = dict(schwarz_p=1, gyroid=2, schwarz_d=math.sqrt(2), iwp=6,
                      neovius=7, fischer_koch_s=4)


def _layout(request):
    p = resolved_parameters(request)
    inner, outer = p['inner_diameter_mm']/2, p['outer_diameter_mm']/2
    a,b = free_core_radii(p)
    if b <= a:
        raise ValueError('Diameters/rings leave insufficient radial TPMS gap')
    n=p['circumferential_repeats']
    reference=(inner+outer)/2
    shear=abs(math.tan(math.radians(p.get('cell_tilt_deg',0))))
    twist=abs(math.radians(p.get('cell_twist_deg',0)))
    rates = (n/inner, n*shear/reference+2*math.pi*p['radial_cells']*(1+abs(p.get('radial_cell_bias',0)))/(b-a),
             (n*twist+2*math.pi*p['axial_cells'])/p['width_mm'])
    # Each Primitive partial derivative is <=1; each Gyroid partial is <=2.
    bound = math.sqrt(sum(v*v for v in rates))*PARTIAL_BOUNDS[_family(request)]
    return inner, outer, a, b, bound


def _spacing(request):
    p = resolved_parameters(request)
    _,_,a,b,bound = _layout(request)
    if request['representation'].startswith('network_'):
        # Network sampling resolves each mapped period, not a nonexistent band.
        features=[min(2*math.pi*(p['inner_diameter_mm']/2)/p['circumferential_repeats'],
                      (b-a)/p['radial_cells'],p['width_mm']/p['axial_cells'])/8]
    elif p.get('density_mode') == 'wall_thickness':
        features=[p['wall_thickness_mm']*.75]
    else:
        p['iso_half_band']=density(p,_family(request),a,b)['half_band']
        features = [2*_minimum_band(p)/bound]
    features += [p[k+'_ring_thickness_mm'] for k in ('inner','outer') if p[k+'_ring']]
    return min(features)/3


def preflight(request):
    _layout(request)
    if request['parameters'].get('density_mode') == 'wall_thickness':
        from .airless_material import wall_calibration
        wall_calibration(request)


def _minimum_band(p):
    return p['iso_half_band']*(1-abs(p.get('radial_band_gradient',0)))*(1-abs(p.get('axial_band_gradient',0)))


def _family(request):
    return FAMILIES[request['geometry_id'].removeprefix('airless_tpms_')]


def sampling_shape(request):
    spacing = min(_spacing(request), max(request['specimen_size_mm'])/(request['resolution']-1))
    return tuple(math.ceil(extent/spacing)+1 for extent in request['specimen_size_mm'])


def generate_field(grid, request):
    p = resolved_parameters(request)
    inner, outer, a, b, bound = _layout(request)
    if max(grid['spacing_mm']) > _spacing(request)*(1+1e-12):
        raise ValueError('Sampling grid does not resolve the cylindrical nodal band')
    x,y,z = (grid[k] for k in ('x','y','z'))
    radial = np.hypot(x,y)
    name = _family(request)
    mode=request['representation']
    calibration=density(p,name,a,b,representation=mode)
    value=nodal(name,*coordinates(p,radial,np.arctan2(y,x),z,a,b))
    # Positive scaling makes union/intersection compatible with the mm ring fields;
    # it does not turn a Fourier band into an exact signed-distance wall.
    metadata={}
    if mode.startswith('network_'):
        field=(calibration['level']-value if mode=='network_positive' else value-calibration['level'])/bound
        definition='signed_nodal_solid_network'
    elif p.get('density_mode') == 'wall_thickness':
        from .airless_material import wall_distance, wall_calibration
        # The material is clipped to this annulus below; skip costly projection
        # in the bore and exterior without modifying any accepted surface.
        root,tip=attachment_radii(p)
        active=(radial>=root)&(radial<=tip)
        field=np.full(x.shape,p['width_mm'],dtype=float)
        field[active]=wall_distance(name,p,np.asarray([x[active],y[active],z[active]]),a,b)-p['wall_thickness_mm']/2
        metadata['wall_calibration']=wall_calibration(request)
        definition='calibrated_local_cartesian_projection_mm'
    else:
        p['iso_half_band']=calibration['half_band']
        band=p['iso_half_band']*band_scale(p,radial,z,a,b)
        field = (np.abs(value-p.get('level_offset',0))-band)/bound
        definition='dimensionless_nodal_half_band'
        metadata.update(iso_half_band=p['iso_half_band'],minimum_band_width_bound_mm=2*_minimum_band(p)/bound)
    # Extend the unchanged free-core mapping into half of each ring. Keep
    # attachment depth separate from the cell phase/pitch and VF domain.
    root,tip = attachment_radii(p)
    field = np.maximum(field,np.maximum(root-radial,radial-tip))
    if p['inner_ring']:
        field = join_fields(field, np.maximum(inner-radial, radial-a),p.get('joint_blend_mm',0))
    if p['outer_ring']:
        field = join_fields(field, np.maximum(b-radial, radial-outer),p.get('joint_blend_mm',0))
    field = np.maximum(field, np.maximum(inner-radial, radial-outer))
    return dict(field=field, units='mm', bounds_mm=grid['bounds_mm'],
                regularize_nodal_zero_level=True,
                method='cylindrical_tpms_nodal_band' if mode=='cylindrical_sheet' and p.get('density_mode')!='wall_thickness' else 'cylindrical_tpms_'+mode, family=name, design_dimension='3d',
                joint_blend_mm=p.get('joint_blend_mm',0),joint_blend_definition='smooth field union, not a circular fillet',
                thickness_definition=definition, representation=mode,
                angular_repeats=p['circumferential_repeats'],
                density=calibration,
                radial_cells=p['radial_cells'], axial_cells=p['axial_cells'],
                gradient_bound_per_mm=bound, **metadata,
                effective_layout=effective_layout(request),
                limitations='Nonuniform physical thickness; no auxetic, mechanical or print certification',
                validation=dict(ok=True, reject_reasons=[], status='bounded_nodal_band_sampling'))
