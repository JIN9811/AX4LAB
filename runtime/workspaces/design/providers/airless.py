"""Independent annular spoke families, in millimetres and degrees."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import numpy as np
import math
from .strut import union_distance
from .airless_cells import cell_layout, cell_segments
from .airless_parameters import resolved_parameters, effective_layout, warp_fraction, attachment_radii


def preflight(request: dict) -> None:
    p = resolved_parameters(request)
    inner, outer = p["inner_diameter_mm"] / 2, p["outer_diameter_mm"] / 2
    a = inner + (p["inner_ring_thickness_mm"] if p["inner_ring"] else 0)
    b = outer - (p["outer_ring_thickness_mm"] if p["outer_ring"] else 0)
    thickness = p.get("spoke_thickness_mm", p.get("strut_diameter_mm"))
    if b - a <= thickness:
        raise ValueError("Diameters/rings leave insufficient radial spoke gap")
    if request['geometry_id'] in ('airless_honeycomb', 'airless_reentrant'):
        _, _, root, tip, _ = _radii(p)
        cell_layout(p, root, tip)
    if request['geometry_id'] in ('airless_rhombus', 'airless_antitetrachiral'):
        from .airless_planar_cells import cell_layout as planar_layout
        _, _, root, tip, _ = _radii(p)
        planar_layout(request['geometry_id'].removeprefix('airless_'),p,root,tip)


def _feature_spacing(request):
    p = resolved_parameters(request)
    thickness = p.get("spoke_thickness_mm", p.get("strut_diameter_mm"))
    if 'node_wall_width_mm' in p:
        thickness=min(p['node_wall_width_mm'],p['ligament_width_mm'])
    thickness *= (1-abs(p.get('wall_radial_gradient',0)))*min(1,p.get('tangential_wall_ratio',1))
    samples = 4 if request["geometry_id"] == "airless_crossed" else 3
    features = [thickness] + [p[k + "_ring_thickness_mm"] for k in ("inner", "outer") if p[k + "_ring"]]
    return min(features) / samples


def sampling_shape(request):
    """Refine unresolved features without allocating a large cubic grid.

    Preserve the existing grid for already-resolved requests. On refinement,
    keep spatial spacing at least as fine as the requested longest-axis spacing;
    the receipt records the actual per-axis grid and spacing, not a new design.
    """
    size, resolution = request["specimen_size_mm"], request["resolution"]
    spacing = _feature_spacing(request)
    if max(size) / (resolution - 1) <= spacing:
        shape = [resolution] * 3
    else:
        shape = [math.ceil(extent / spacing) + 1 for extent in size]
    if request["geometry_id"] == "airless_twisted":
        # A thin, twisted tire still needs enough axial slices to resolve the
        # tangential travel. Thickness-only spacing can alias a whole spoke pitch.
        travel = math.radians(abs(request["parameters"]["twist_deg"])) * size[0] / 2 * (1+abs(request['parameters'].get('twist_bias',0)))
        shape[2] = max(shape[2], math.ceil(travel / spacing) + 1)
    return tuple(shape)


def _radii(p):
    """Spoke centerlines end at each enabled ring's midpoint (finite union)."""
    inner, outer = p["inner_diameter_mm"] / 2, p["outer_diameter_mm"] / 2
    radius = p.get("spoke_thickness_mm", p.get("strut_diameter_mm")) / 2
    a,b = attachment_radii(p,free_end_clearance=radius)
    return inner, outer, a, b, radius


def reference_spoke_curve(family, p):
    """One exact planar spoke centerline before annular repetition/rotation."""
    _, _, a, b, _ = _radii(p)
    t = np.linspace(0, 1, 33) if family != "straight" else np.array([0., 1.])
    r = a + (b-a)*t
    offset = np.deg2rad(p.get("endpoint_offset_deg", 0))*t
    wave_phase = np.deg2rad(p.get('wave_phase_deg', 0))
    wave = np.sin(2*np.pi*p.get('wave_count', 1)*t+wave_phase)
    wave -= ((1-t)*np.sin(wave_phase)
             + t*np.sin(2*np.pi*p.get('wave_count', 1)+wave_phase))
    tangent = (p.get('wave_amplitude_mm', 0)*wave
               *(1+p.get('wave_amplitude_gradient', 0)*(2*t-1))
               if family == 'sinusoidal'
               else 4*p.get('bow_mm', 0)*t*(1-t)
               *(1+p.get('bow_asymmetry', 0)*(2*t-1)))
    return np.column_stack((r*np.cos(offset)-tangent*np.sin(offset),
                            r*np.sin(offset)+tangent*np.cos(offset)))


def _planar_segments(family, p, *, with_widths=False):
    """Explicit XY centerlines. Bow=4*b*t*(1-t); sine=A*sin(2*pi*k*t).

    Honeycomb uses flat-top hexagons in an unwrapped periodic circumferential
    coordinate. A full ring contains 2*repeats columns, preserving seam parity.
    It is a rolled, radially distorted honeycomb, not regular Cartesian cells.
    """
    _, _, a, b, _ = _radii(p)
    phase = np.deg2rad(p["phase_deg"])
    segments = []
    if family in ('honeycomb', 'reentrant'):
        segments = cell_segments(p, a, b, with_widths=True)
    elif family in ('rhombus','antitetrachiral'):
        from .airless_planar_cells import cell_segments as planar_segments
        segments=planar_segments(family,p,a,b,with_widths=True)
    else:
        x, y = reference_spoke_curve(family, p).T
        for angle in phase + np.arange(p["spoke_count"])*2*np.pi/p["spoke_count"]:
            points = np.column_stack((x*np.cos(angle)-y*np.sin(angle), x*np.sin(angle)+y*np.cos(angle)))
            segments.extend((first,last,1.) for first,last in zip(points[:-1],points[1:]))
    # Shared hexagon edges are emitted by two cells. Weld deterministic endpoints.
    unique={}
    for first,last,ratio in segments:
        if np.linalg.norm(first-last)<=1e-9: continue
        key=tuple(sorted((tuple(np.round(first,9)),tuple(np.round(last,9)))))
        unique[key]=max(unique.get(key,0),ratio)
    keys=sorted(unique)
    lines=np.asarray(keys)
    return (lines,np.array([unique[k] for k in keys])) if with_widths else lines


def _planar_distance(x, y, segments, radius, *, ratios=None, gradient=0, root=0, tip=1, allowance=0., positive_support_mm=0.):
    """Bounded AABB evaluation of a 2D capsule union (including round endpoints)."""
    if ratios is None: ratios=np.ones(len(segments))
    result = np.full(x.shape, radius*max(ratios,default=1)*(1+abs(gradient)) + 1. + positive_support_mm, dtype=np.float64)
    work = 0
    for (a, b),ratio in zip(segments,ratios):
        local_radius=radius*ratio
        margin = local_radius*(1+abs(gradient)) + allowance + 1. + positive_support_mm
        mask = ((x >= min(a[0],b[0])-margin) & (x <= max(a[0],b[0])+margin) &
                (y >= min(a[1],b[1])-margin) & (y <= max(a[1],b[1])+margin))
        work += int(np.count_nonzero(mask))
        if work > 10_000_000 or len(segments) > 12000:
            raise ValueError("Planar segment work exceeds numerical resource budget")
        dx, dy = x[mask]-a[0], y[mask]-a[1]
        v = b-a
        t = np.clip((dx*v[0]+dy*v[1])/np.dot(v,v), 0, 1)
        taper=1+gradient*(2*np.clip((np.hypot(x[mask],y[mask])-root)/(tip-root),0,1)-1)
        result[mask] = np.minimum(result[mask], np.hypot(dx-t*v[0],dy-t*v[1])-local_radius*taper-allowance)
    return result


def _wall_body_segments(segments, inner, outer):
    """Exclude only rounded free-end caps from the shaft-width proof."""
    clipped=[]
    for a,b in segments:
        v=b-a
        aa=float(v@v);bb=float(2*(a@v))
        cuts=[0.,1.]
        for radius in (inner,outer):
            discriminant=bb*bb-4*aa*(float(a@a)-radius*radius)
            if discriminant>=0:
                cuts.extend(t for t in ((-bb-math.sqrt(discriminant))/(2*aa),
                                        (-bb+math.sqrt(discriminant))/(2*aa)) if 0<t<1)
        cuts=sorted(set(cuts))
        for low,high in zip(cuts[:-1],cuts[1:]):
            if high-low>1e-10 and inner<=np.linalg.norm(a+((low+high)/2)*v)<=outer:
                clipped.append([a+low*v,a+high*v])
    return np.asarray(clipped)


def generate_field(grid: dict, request: dict) -> dict:
    preflight(request)
    if max(grid["spacing_mm"]) > _feature_spacing(request) * (1 + 1e-12):
        raise ValueError("Sampling grid does not resolve the minimum annular feature")
    p = resolved_parameters(request)
    family = request["geometry_id"].removeprefix("airless_")
    inner, outer, a, b, radius = _radii(p)
    x, y, z = grid["x"], grid["y"], grid["z"]
    radial = np.hypot(x, y)
    if family == "crossed":
        segments = []
        phase = np.deg2rad(p["phase_deg"])
        n = p["spoke_count"]
        zs = np.linspace(-p["width_mm"]/2 + radius, p["width_mm"]/2 - radius, p["axial_bays"]+1)
        for low, high in zip(zs[:-1], zs[1:]):
            for i in range(n):
                for sign in (-1, 1):
                    t0 = phase + i*2*np.pi/n
                    t1 = phase + (i + sign*p["connection_offset"])*2*np.pi/n
                    segments.append([[a*np.cos(t0), a*np.sin(t0), low],
                                     [b*np.cos(t1), b*np.sin(t1), high]])
                    segments.append([[b*np.cos(t1), b*np.sin(t1), low],
                                     [a*np.cos(t0), a*np.sin(t0), high]])
        gradient=p.get('wall_radial_gradient',0)
        maximum=radius*(1+abs(gradient))
        field = union_distance(grid, segments, maximum, request["orientation_deg"],positive_support_mm=2*p.get('joint_blend_mm',0))
        field += maximum-radius*(1+gradient*(2*np.clip((radial-a)/(b-a),0,1)-1))
    else:
        segments,ratios = _planar_segments("curved" if family == "twisted" else family, p,with_widths=True)
        options=dict(ratios=ratios,gradient=p.get('wall_radial_gradient',0),root=a,tip=b,
                     positive_support_mm=2*p.get('joint_blend_mm',0),
                     allowance=grid.get('planar_wall_allowance_mm',0.) if grid.get('planar_section') else 0.)
        if family == "twisted" and p["twist_deg"]:
            field = np.empty(grid["shape"])
            for index in range(field.shape[2]):
                axial=float(z[0,0,index])/p['width_mm']+.5
                theta = np.deg2rad(p['twist_deg'])*(warp_fraction(axial,p.get('twist_bias',0))-.5)
                xx, yy = x[:,:,index], y[:,:,index]
                field[:,:,index] = _planar_distance(xx*np.cos(theta)+yy*np.sin(theta),
                    -xx*np.sin(theta)+yy*np.cos(theta), segments, radius,**options)
        else:
            section = _planar_distance(x[:,:,0], y[:,:,0], segments, radius,**options)
            field = np.broadcast_to(section[:,:,None], grid["shape"]).copy()
    from .airless_junctions import join_fields
    if p["inner_ring"]:
        field = join_fields(field, np.maximum(inner-radial, radial-(inner+p["inner_ring_thickness_mm"])),p.get('joint_blend_mm',0))
    if p["outer_ring"]:
        field = join_fields(field, np.maximum((outer-p["outer_ring_thickness_mm"])-radial, radial-outer),p.get('joint_blend_mm',0))
    # Analytic annular boundary: no strut cap or bow may protrude into the bore.
    field = np.maximum(field, np.maximum(inner-radial, radial-outer))
    metadata = {'cell_layout': cell_layout(p, a, b)} if family in ('honeycomb', 'reentrant') else {}
    if grid.get('planar_section') and family not in ('twisted','crossed'):
        angle=np.deg2rad(request['orientation_deg'][2])
        rotation=np.array([[np.cos(angle),-np.sin(angle)],[np.sin(angle),np.cos(angle)]])
        # The domain trim is not a spoke sidewall. This allowance identifies
        # its sampled circular edges without excluding internal junctions.
        clip_tolerance=(sum(float(s)**2 for s in grid['spacing_mm'][:2])/(4*inner)
                        +4*np.finfo(np.float32).eps*max(request['specimen_size_mm']))
        free_caps=not (p['inner_ring'] and p['outer_ring'])
        checked_segments=segments if not free_caps else _wall_body_segments(segments,
            inner if p['inner_ring'] else a+radius,
            outer if p['outer_ring'] else b-radius)
        metadata['_planar_wall_constraints'] = dict(segments=checked_segments @ rotation.T,
            free_end_caps_excluded=free_caps,
            annular_clip=[inner,outer,float(clip_tolerance)],
            radius_mm=float(radius*min(ratios)*(1-abs(p.get('wall_radial_gradient',0)))))
    return dict(field=field, units="mm", bounds_mm=grid["bounds_mm"],
                regularize_ring_zero_level=family in ('twisted','crossed'),
                method="annular_centerline_capsule_union", family=family,
                design_dimension="3d" if family in ("twisted","crossed") else "2d",
                thickness_definition="in_section_width" if family != "crossed" else "capsule_diameter",
                effective_layout=effective_layout(request),
                validation=dict(ok=True, reject_reasons=[], status="bounded_feature_sampling"), **metadata)
