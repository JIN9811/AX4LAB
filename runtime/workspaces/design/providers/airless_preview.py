"""Bounded, read-only reference cells; never printable tire geometry."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math

import numpy as np

from .airless import _radii, reference_spoke_curve
from .airless_cells import cell_layout
from .airless_density import band_scale, coordinates, density
from .airless_parameters import effective_layout, free_core_radii, resolved_parameters, warp_fraction
from .tpms import nodal


_LABELS = {
    "straight": "Straight spoke",
    "curved": "Curved spoke",
    "sinusoidal": "Sinusoidal spoke",
    "twisted": "Twisted spoke sweep",
    "crossed": "Crossed strut bay",
    "honeycomb": "Honeycomb cell",
    "reentrant": "Re-entrant cell",
    "tpms_primitive": "Primitive",
    "tpms_gyroid": "Gyroid",
    "tpms_diamond": "Diamond",
    "tpms_iwp": "I-WP",
    "tpms_neovius": "Neovius",
    "tpms_fischer_koch_s": "Fischer–Koch S",
    "bcc": "BCC spatial beam cell",
    "fcc": "FCC spatial beam cell",
    "octet": "Octet spatial beam cell",
    "rhombus": "Rhombus cell",
    "antitetrachiral": "Alternating tangential-node 2×2 period",
    "layered": "Two-zone planar-cell assembly",
}
_MAX_POINTS = 25_000


def _vtk_lines(polylines):
    points, lines = [], []
    for vertices in polylines:
        vertices = np.asarray(vertices, dtype=float)
        if len(vertices) < 2:
            continue
        start = len(points)
        points.extend(vertices.tolist())
        lines.extend([len(vertices), *range(start, start+len(vertices))])
    return np.asarray(points, dtype=float), lines


def _triangles(faces):
    return np.column_stack((np.full(len(faces), 3, dtype=int), faces)).ravel().tolist()


def _offset_connectivity(connectivity, offset):
    result, cursor = [], 0
    while cursor < len(connectivity):
        count = connectivity[cursor]
        result.extend([count, *(index+offset for index in connectivity[cursor+1:cursor+1+count])])
        cursor += count+1
    return result


def _wall_surface(curves, thickness):
    """Closed swept wall around matching centerline curves."""
    curves = np.asarray(curves, dtype=float)
    layers, count, _ = curves.shape
    if layers < 2 or count < 2:
        raise ValueError("Wall preview requires two sweep layers and two curve points")
    tangent = np.gradient(curves[:, :, :2], axis=1)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=2, keepdims=True), 1e-12)
    normals = np.stack((-tangent[:, :, 1], tangent[:, :, 0]), axis=2)
    points = np.repeat(curves[:, None, :, :], 2, axis=1)
    points[:, 0, :, :2] -= normals*thickness/2
    points[:, 1, :, :2] += normals*thickness/2
    points = points.reshape(-1, 3)

    def index(layer, side, point):
        return (layer*2+side)*count+point

    faces = []
    for layer in range(layers-1):
        for side in range(2):
            for point in range(count-1):
                a, b = index(layer, side, point), index(layer, side, point+1)
                c, d = index(layer+1, side, point+1), index(layer+1, side, point)
                faces.extend(((a, b, c), (a, c, d)))
        for point in (0, count-1):
            a, b = index(layer, 0, point), index(layer, 1, point)
            c, d = index(layer+1, 1, point), index(layer+1, 0, point)
            faces.extend(((a, b, c), (a, c, d)))
    for layer in (0, layers-1):
        for point in range(count-1):
            a, b = index(layer, 0, point), index(layer, 0, point+1)
            c, d = index(layer, 1, point+1), index(layer, 1, point)
            faces.extend(((a, b, c), (a, c, d)))
    return points, faces


def _wall_result(family, centerlines, wall_sections, thickness, *, label_note=None):
    thicknesses = ([float(thickness)]*len(wall_sections) if np.isscalar(thickness)
                   else [float(value) for value in thickness])
    if len(thicknesses) != len(wall_sections):
        raise ValueError("Each reference wall section requires one thickness")
    surface_points, faces = [], []
    for curves, local_thickness in zip(wall_sections, thicknesses):
        points, local_faces = _wall_surface(curves, local_thickness)
        offset = len(surface_points)
        surface_points.extend(points.tolist())
        faces.extend(tuple(index+offset for index in face) for face in local_faces)
    line_points, lines = _vtk_lines(centerlines)
    lines = _offset_connectivity(lines, len(surface_points))
    points = np.vstack((np.asarray(surface_points), line_points))
    return _result(family, points, lines=lines, polys=_triangles(faces), label_note=label_note)


def _tube_result(family, polylines, diameter, *, label_note=None):
    points, faces = [], []
    sides = 8
    for polyline in polylines:
        for start, end in zip(np.asarray(polyline[:-1], dtype=float), np.asarray(polyline[1:], dtype=float)):
            axis = end-start
            axis /= np.linalg.norm(axis)
            seed = np.array([0., 0., 1.]) if abs(axis[2]) < .9 else np.array([0., 1., 0.])
            first = np.cross(axis, seed); first /= np.linalg.norm(first)
            second = np.cross(axis, first)
            offset = len(points)
            for center in (start, end):
                for angle in np.linspace(0, 2*math.pi, sides, endpoint=False):
                    points.append((center+diameter/2*(math.cos(angle)*first+math.sin(angle)*second)).tolist())
            points.extend((start.tolist(), end.tolist()))
            for side in range(sides):
                following = (side+1) % sides
                faces.extend(((offset+side, offset+following, offset+sides+following),
                              (offset+side, offset+sides+following, offset+sides+side),
                              (offset+2*sides, offset+following, offset+side),
                              (offset+2*sides+1, offset+sides+side, offset+sides+following)))
    line_points, lines = _vtk_lines(polylines)
    lines = _offset_connectivity(lines, len(points))
    return _result(family, np.vstack((np.asarray(points), line_points)),
                   lines=lines, polys=_triangles(faces), label_note=label_note)


def _result(family, points, *, lines=None, polys=None, label_note=None):
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    if not 1 < len(points) <= _MAX_POINTS or not np.isfinite(points).all():
        raise ValueError("Reference-cell preview exceeds display budget or contains invalid points")
    result = {
        "kind": "reference_unit_cell",
        "label": f"Unwrapped reference cell — {_LABELS[family]}"
                 + (f" · {label_note}" if label_note else ""),
        "units": "mm",
        "geometry_validated": False,
        "points": points.ravel().tolist(),
        "bounds_mm": [points.min(axis=0).tolist(), points.max(axis=0).tolist()],
    }
    if lines:
        result["lines"] = [int(value) for value in lines]
    if polys:
        result["polys"] = [int(value) for value in polys]
    if not result.get("lines") and not result.get("polys"):
        raise ValueError("Reference-cell preview contains no display geometry")
    return result


def _grading_note(p):
    if abs(p.get("wall_radial_gradient", 0)) > 1e-12:
        return "Reference cell · uniform walls; tire-wide grading in final STL"
    return None


def _unwrapped_spoke(family, p):
    curve = reference_spoke_curve(family, p)
    _, _, a, b, _ = _radii(p)
    reference = (a+b)/2
    angle = np.unwrap(np.arctan2(curve[:, 1], curve[:, 0]))
    radial = np.linalg.norm(curve, axis=1)-reference
    return np.column_stack((reference*angle, radial, np.zeros(len(curve))))


def _planar_preview(family, p):
    base = "curved" if family == "twisted" else family
    curve = _unwrapped_spoke(base, p)
    if family != "twisted":
        lower, upper = curve.copy(), curve.copy()
        lower[:, 2], upper[:, 2] = -p["width_mm"]/2, p["width_mm"]/2
        return _wall_result(family, [curve], [[lower, upper]], p["spoke_thickness_mm"],
                            label_note=_grading_note(p))

    _, _, a, b, _ = _radii(p)
    reference = (a+b)/2
    width = p["width_mm"]
    layers = []
    for axial in np.linspace(0, 1, 9):
        theta = math.radians(p["twist_deg"])*(warp_fraction(axial, p.get("twist_bias", 0))-.5)
        layer = curve.copy()
        layer[:, 0] += reference*theta
        layer[:, 2] = width*(axial-.5)
        layers.append(layer)
    centerlines = list(layers)
    centerlines.extend(np.asarray([layer[index] for layer in layers])
                       for index in np.linspace(0, len(curve)-1, 9, dtype=int))
    return _wall_result(family, centerlines, [layers], p["spoke_thickness_mm"],
                        label_note=_grading_note(p))


def _crossed_preview(p):
    _, _, a, b, radius = _radii(p)
    reference = (a+b)/2
    radial = (a-reference, b-reference)
    width = p["width_mm"]
    zs = np.linspace(-width/2+radius, width/2-radius, p["axial_bays"]+1)
    travel = reference*p["connection_offset"]*2*math.pi/p["spoke_count"]
    polylines = []
    for low, high in zip(zs[:-1], zs[1:]):
        for sign in (-1, 1):
            polylines.extend((
                [[0, radial[0], low], [sign*travel, radial[1], high]],
                [[sign*travel, radial[1], low], [0, radial[0], high]],
            ))
    return _tube_result("crossed", polylines, p["strut_diameter_mm"],
                        label_note=_grading_note(p))


def _cell_preview(family, p):
    _, _, a, b, _ = _radii(p)
    layout = cell_layout(p, a, b)
    length = layout["reference_inclined_wall_length_mm"]
    straight = layout["tangential_wall_length_mm"]
    angle = math.radians(p["cell_angle_deg"])
    dx = length*math.sin(angle)
    dy = length*math.cos(angle)*p.get("cell_radial_scale", 1)
    vertices = np.asarray([
        [straight/2+dx, 0], [straight/2, dy], [-straight/2, dy],
        [-straight/2-dx, 0], [-straight/2, -dy], [straight/2, -dy],
        [straight/2+dx, 0],
    ])
    vertices[:, 0] += math.tan(math.radians(p.get("cell_tilt_deg", 0)))*vertices[:, 1]
    vertices = np.column_stack((vertices, np.zeros(len(vertices))))
    sections = []
    for start, end in zip(vertices[:-1], vertices[1:]):
        lower = np.asarray([start, end]); lower[:, 2] = -p["width_mm"]/2
        upper = np.asarray([start, end]); upper[:, 2] = p["width_mm"]/2
        sections.append([lower, upper])
    thickness = p["spoke_thickness_mm"]
    ratio = p.get("tangential_wall_ratio", 1)
    thicknesses = [thickness*(ratio if index in (1, 4) else 1) for index in range(6)]
    return _wall_result(family, [vertices], sections, thicknesses,
                        label_note=_grading_note(p))


def _capped_network_surface(field, spacing):
    """Close the occupied side at the reference crop, not at a tire boundary."""
    from skimage.measure import marching_cubes

    # An exterior positive layer closes the negative (material) region. Project
    # only that layer's surface back onto the crop planes; the nodal interface
    # inside the cell is unchanged. Weld collapsed crop-edge/corner vertices.
    exterior = max(1., float(np.max(np.abs(field))))
    padded = np.pad(field, 1, constant_values=exterior)
    vertices, faces, _, _ = marching_cubes(padded.astype(np.float32), level=0, spacing=spacing)
    extent = (np.asarray(field.shape)-1)*spacing
    vertices = np.clip(vertices-np.asarray(spacing), 0, extent)
    vertices, inverse = np.unique(vertices, axis=0, return_inverse=True)
    faces = inverse[faces]
    keep = ((faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2])
            & (faces[:, 2] != faces[:, 0]))
    return vertices, faces[keep]


def _tpms_preview(family, request, p):
    from skimage.measure import marching_cubes

    a, b = free_core_radii(p)
    layout = effective_layout(request)
    tangential_pitch = layout["circumferential_pitch_mm"]
    radial_pitch = layout["radial_pitch_mm"]
    axial_pitch = layout["axial_pitch_mm"]
    reference = (p["inner_diameter_mm"]+p["outer_diameter_mm"])/4
    count = 23
    u, v, w = np.meshgrid(*(np.linspace(0, 1, count) for _ in range(3)), indexing="ij")
    tangential = (u-.5)*tangential_pitch
    radial = a+v*radial_pitch
    z = (w-.5)*axial_pitch
    theta = (math.radians(p["phase_deg"]) + tangential/reference
             + math.tan(math.radians(p.get("cell_tilt_deg", 0)))*(radial-a)/reference
             + math.radians(p.get("cell_twist_deg", 0))*z/p["width_mm"])
    from .airless_tpms import _family
    name = _family(request)
    mode = request['representation']
    calibration = density(p, name, a, b, representation=mode)
    value = nodal(name, *coordinates(p, radial, theta, z, a, b))
    if mode.startswith('network_'):
        field = calibration['level']-value if mode=='network_positive' else value-calibration['level']
        side = 'Positive' if mode == 'network_positive' else 'Negative'
        relation = '≥' if mode == 'network_positive' else '≤'
        label = f"{side} solid network (f {relation} {calibration['level']:.3g}) · reference crop caps"
    elif p.get('density_mode') == 'wall_thickness':
        from .airless_material import wall_distance
        xyz=np.asarray([radial*np.cos(theta),radial*np.sin(theta),z])
        field=wall_distance(name,p,xyz,a,b)-p['wall_thickness_mm']/2
        label = f"Physical wall · {p['wall_thickness_mm']:g} mm target (local approximation)"
    else:
        field = np.abs(value-p.get("level_offset", 0))-calibration['half_band']*band_scale(p, radial, z, a, b)
        label = 'Nodal band (dimensionless)'
    spacing = tuple(extent/(count-1) for extent in (tangential_pitch, radial_pitch, axial_pitch))
    if mode.startswith('network_'):
        vertices, faces = _capped_network_surface(field, spacing)
    else:
        vertices, faces, _, _ = marching_cubes(field.astype(np.float32), level=0, spacing=spacing)
    vertices -= np.asarray([tangential_pitch/2, radial_pitch/2, axial_pitch/2])
    polys = np.column_stack((np.full(len(faces), 3, dtype=int), faces)).ravel().tolist()
    return _result(family, vertices, polys=polys, label_note=label)


def unit_cell_mesh(request):
    """Return one bounded reference cell, separate from cylindrical placement."""
    p = resolved_parameters(request)
    family = request["geometry_id"].removeprefix("airless_")
    if family in {"straight", "curved", "sinusoidal", "twisted"}:
        return _planar_preview(family, p)
    if family == "crossed":
        return _crossed_preview(p)
    if family in {"honeycomb", "reentrant"}:
        return _cell_preview(family, p)
    if family in {'rhombus','antitetrachiral'}:
        return _expanded_cell_preview(family,p)
    if family=='layered':
        from .airless_assembly import zone_parameters
        parts=[]
        for index in (0,1):
            name,q=zone_parameters(p,index)
            parts.append(_expanded_cell_preview(name,q) if name=='rhombus' else _cell_preview(name,q))
        points=[]; polys=[]; lines=[]; cursor=0.
        for part in parts:
            xyz=np.asarray(part['points']).reshape(-1,3)
            xyz[:,0]+=cursor-xyz[:,0].min()
            offset=len(points)
            points.extend(xyz.tolist())
            polys.extend(_offset_connectivity(part['polys'],offset))
            lines.extend(_offset_connectivity(part.get('lines',[]),offset))
            cursor=xyz[:,0].max()+5
        return _result('layered',points,lines=lines,polys=polys,
            label_note=f"Zone A: {p['zone_a_family']} · Zone B: {p['zone_b_family']} · {p['assembly_mode']} stack; joining band in layout/final STL")
    if family in {'bcc','fcc','octet'}:
        from .strut import cell_graph
        from .airless_spatial import describe_parameters
        layout=describe_parameters(request)
        pitch=np.array([layout['circumferential_pitch_mm'],layout['radial_pitch_mm'],layout['axial_pitch_mm']])
        segments=(cell_graph(family)-.5)*pitch
        segments[:,:,0]+=math.tan(math.radians(p.get('cell_tilt_deg',0)))*segments[:,:,1]
        segments[:,:,0]+=layout['reference_radius_mm']*math.radians(p.get('cell_twist_deg',0))*segments[:,:,2]/p['width_mm']
        return _tube_result(family,segments,p['strut_diameter_mm'])
    if family.startswith('tpms_'):
        return _tpms_preview(family, request, p)
    raise ValueError("Unsupported airless reference-cell family")


def _expanded_cell_preview(family,p):
    from .airless_planar_cells import reference_segments
    _,_,a,b,_=_radii(p)
    edges=reference_segments(family,p,a,b)
    curves=[]; sections=[]; widths=[]
    for start,end,width in edges:
        curve=np.column_stack((np.asarray([start,end]),np.zeros(2)))
        low,high=curve.copy(),curve.copy()
        low[:,2],high[:,2]=-p['width_mm']/2,p['width_mm']/2
        curves.append(curve); sections.append([low,high]); widths.append(width)
    return _wall_result(family,curves,sections,widths)
