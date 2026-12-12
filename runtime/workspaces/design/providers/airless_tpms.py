"""Periodic cylindrical Fourier-nodal sheets; not constant-thickness offsets."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math
import numpy as np
from .tpms import nodal
from .airless_parameters import resolved_parameters, effective_layout, attachment_radii, free_core_radii
from .airless_density import density, coordinates, band_scale, gradient_bound, phase_rates, attach_rings

FAMILIES = dict(primitive='schwarz_p', gyroid='gyroid', diamond='schwarz_d',
                iwp='iwp', neovius='neovius', fischer_koch_s='fischer_koch_s')


def _layout(request):
    p = resolved_parameters(request)
    inner, outer = p['inner_diameter_mm']/2, p['outer_diameter_mm']/2
    a,b = free_core_radii(p)
    if b <= a:
        raise ValueError('Diameters/rings leave insufficient radial TPMS gap')
    bound = gradient_bound(p, _family(request), a, b)
    return inner, outer, a, b, bound


def _spacing_limits(request):
    p = resolved_parameters(request)
    _,_,a,b,bound = _layout(request)
    axial_limit = math.inf
    if request['representation'].startswith('network_'):
        # Preserve 24 intervals per mapped period. Twist contributes extra
        # cycles only in Z, so it need not multiply the XY slab footprint.
        angular, radial, axial = phase_rates(p, a, b)
        features = [min(2*math.pi/max(angular, radial), p['width_mm']/p['axial_cells'])/8]
        axial_limit = 2*math.pi/(24*axial)
    elif p.get('density_mode') == 'wall_thickness':
        features=[p['wall_thickness_mm']*.75]
    else:
        p['iso_half_band']=density(p,_family(request),a,b)['half_band']
        features = [2*_minimum_band(p)/bound]
    features += [p[k+'_ring_thickness_mm'] for k in ('inner','outer') if p[k+'_ring']]
    spacing = min(features)/3
    return spacing, spacing, min(spacing, axial_limit)


def preflight(request):
    _, _, a, b, _ = _layout(request)
    if request['parameters'].get('density_mode') == 'volume_fraction':
        density(resolved_parameters(request), _family(request), a, b, request['representation'])
    if request['parameters'].get('density_mode') == 'wall_thickness':
        from .airless_material import wall_calibration
        wall_calibration(request)


def _minimum_band(p):
    return p['iso_half_band']*(1-abs(p.get('radial_band_gradient',0)))*(1-abs(p.get('axial_band_gradient',0)))


def _family(request):
    return FAMILIES[request['geometry_id'].removeprefix('airless_tpms_')]


def sampling_shape(request):
    size = request['specimen_size_mm']
    requested = max(size)/(request['resolution']-1)
    return tuple(math.ceil(extent/min(limit, requested))+1
                 for extent, limit in zip(size, _spacing_limits(request)))


def generate_field(grid, request):
    p = resolved_parameters(request)
    _, _, a, b, bound = _layout(request)
    if any(step > limit*(1+1e-12) for step, limit in zip(grid['spacing_mm'], _spacing_limits(request))):
        raise ValueError('Sampling grid does not resolve the cylindrical nodal field')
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
    field = attach_rings(field, p, radial, a, b)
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
