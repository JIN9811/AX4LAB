"""Independent annular spoke families, in millimetres and degrees."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import numpy as np
import math
from .strut import union_distance


def preflight(request: dict) -> None:
    p = request["parameters"]
    inner, outer = p["inner_diameter_mm"] / 2, p["outer_diameter_mm"] / 2
    a = inner + (p["inner_ring_thickness_mm"] if p["inner_ring"] else 0)
    b = outer - (p["outer_ring_thickness_mm"] if p["outer_ring"] else 0)
    thickness = p.get("spoke_thickness_mm", p.get("strut_diameter_mm"))
    if b - a <= thickness:
        raise ValueError("Diameters/rings leave insufficient radial spoke gap")


def _feature_spacing(request):
    p = request["parameters"]
    thickness = p.get("spoke_thickness_mm", p.get("strut_diameter_mm"))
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
        travel = math.radians(abs(request["parameters"]["twist_deg"])) * size[0] / 2
        shape[2] = max(shape[2], math.ceil(travel / spacing) + 1)
    return tuple(shape)


def _radii(p):
    """Spokes extend half a thickness into each enabled ring (finite union)."""
    inner, outer = p["inner_diameter_mm"] / 2, p["outer_diameter_mm"] / 2
    radius = p.get("spoke_thickness_mm", p.get("strut_diameter_mm")) / 2
    a = inner + (p["inner_ring_thickness_mm"] - radius if p["inner_ring"] else radius)
    b = outer - (p["outer_ring_thickness_mm"] - radius if p["outer_ring"] else radius)
    return inner, outer, a, b, radius


def _planar_segments(family, p):
    """Explicit XY centerlines. Bow=4*b*t*(1-t); sine=A*sin(2*pi*k*t).

    Honeycomb uses flat-top hexagons in an unwrapped periodic circumferential
    coordinate. A full ring contains 2*repeats columns, preserving seam parity.
    It is a rolled, radially distorted honeycomb, not regular Cartesian cells.
    """
    _, _, a, b, _ = _radii(p)
    phase = np.deg2rad(p["phase_deg"])
    segments = []
    if family == "honeycomb":
        count, rows = p["circumferential_repeats"], p["radial_rows"]
        # Hexagons span y=0..rows*sqrt(3), clipped at ring-overlap radii.
        height = rows * np.sqrt(3)
        for col in range(2 * count):
            for row in range(-1, rows + 1):
                center = np.array([1.5 * col, np.sqrt(3) * (row + .5 * (col % 2))])
                vertices = center + np.column_stack((np.cos(np.arange(7)*np.pi/3), np.sin(np.arange(7)*np.pi/3)))
                for first, last in zip(vertices[:-1], vertices[1:]):
                    dy = last[1] - first[1]
                    lo, hi = 0., 1.
                    if abs(dy) < 1e-10:
                        if not 0 <= first[1] <= height: continue
                    else:
                        ends = sorted(((0-first[1])/dy, (height-first[1])/dy))
                        lo, hi = max(lo, ends[0]), min(hi, ends[1])
                        if hi <= lo: continue
                    # Small chord pieces accurately roll circumferential edges.
                    uv = first + np.linspace(lo, hi, 5)[:, None] * (last-first)
                    theta = uv[:,0] * (2*np.pi/(3*count)) + phase
                    r = a + (b-a)*uv[:,1]/height
                    points = np.column_stack((r*np.cos(theta), r*np.sin(theta)))
                    segments.extend(zip(points[:-1], points[1:]))
    else:
        t = np.linspace(0, 1, 33) if family != "straight" else np.array([0., 1.])
        r = a + (b-a)*t
        offset = np.deg2rad(p.get("endpoint_offset_deg", 0))*t
        tangent = (p.get("wave_amplitude_mm", 0)*np.sin(2*np.pi*p.get("wave_count", 1)*t)
                   if family == "sinusoidal" else 4*p.get("bow_mm", 0)*t*(1-t))
        x, y = r*np.cos(offset)-tangent*np.sin(offset), r*np.sin(offset)+tangent*np.cos(offset)
        for angle in phase + np.arange(p["spoke_count"])*2*np.pi/p["spoke_count"]:
            points = np.column_stack((x*np.cos(angle)-y*np.sin(angle), x*np.sin(angle)+y*np.cos(angle)))
            segments.extend(zip(points[:-1], points[1:]))
    # Shared hexagon edges are emitted by two cells. Weld deterministic endpoints.
    return np.asarray(sorted({tuple(sorted((tuple(np.round(a, 9)), tuple(np.round(b, 9)))))
                              for a,b in segments if np.linalg.norm(a-b) > 1e-9}))


def _planar_distance(x, y, segments, radius):
    """Bounded AABB evaluation of a 2D capsule union (including round endpoints)."""
    result = np.full(x.shape, radius + 1., dtype=np.float64)
    work = 0
    for a, b in segments:
        margin = radius + 1.
        mask = ((x >= min(a[0],b[0])-margin) & (x <= max(a[0],b[0])+margin) &
                (y >= min(a[1],b[1])-margin) & (y <= max(a[1],b[1])+margin))
        work += int(np.count_nonzero(mask))
        if work > 10_000_000 or len(segments) > 12000:
            raise ValueError("Planar segment work exceeds numerical resource budget")
        dx, dy = x[mask]-a[0], y[mask]-a[1]
        v = b-a
        t = np.clip((dx*v[0]+dy*v[1])/np.dot(v,v), 0, 1)
        result[mask] = np.minimum(result[mask], np.hypot(dx-t*v[0],dy-t*v[1])-radius)
    return result


def generate_field(grid: dict, request: dict) -> dict:
    preflight(request)
    if max(grid["spacing_mm"]) > _feature_spacing(request) * (1 + 1e-12):
        raise ValueError("Sampling grid does not resolve the minimum annular feature")
    p = request["parameters"]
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
        field = union_distance(grid, segments, radius, request["orientation_deg"])
    else:
        segments = _planar_segments("curved" if family == "twisted" else family, p)
        if family == "twisted" and p["twist_deg"]:
            field = np.empty(grid["shape"])
            for index in range(field.shape[2]):
                theta = np.deg2rad(p["twist_deg"]) * float(z[0,0,index]) / p["width_mm"]
                xx, yy = x[:,:,index], y[:,:,index]
                field[:,:,index] = _planar_distance(xx*np.cos(theta)+yy*np.sin(theta),
                    -xx*np.sin(theta)+yy*np.cos(theta), segments, radius)
        else:
            section = _planar_distance(x[:,:,0], y[:,:,0], segments, radius)
            field = np.broadcast_to(section[:,:,None], grid["shape"]).copy()
    if p["inner_ring"]:
        field = np.minimum(field, np.maximum(inner-radial, radial-(inner+p["inner_ring_thickness_mm"])))
    if p["outer_ring"]:
        field = np.minimum(field, np.maximum((outer-p["outer_ring_thickness_mm"])-radial, radial-outer))
    # Analytic annular boundary: no strut cap or bow may protrude into the bore.
    field = np.maximum(field, np.maximum(inner-radial, radial-outer))
    return dict(field=field, units="mm", bounds_mm=grid["bounds_mm"],
                method="annular_centerline_capsule_union", family=family,
                design_dimension="3d" if family in ("twisted","crossed") else "2d",
                thickness_definition="in_section_width" if family != "crossed" else "capsule_diameter",
                validation=dict(ok=True, reject_reasons=[], status="bounded_feature_sampling"))
