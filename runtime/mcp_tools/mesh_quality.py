"""Inspect serialized STL topology; only remove degenerate/duplicate faces.

No hole filling, smoothing, remeshing, component removal or normal repair is
performed here. A remaining defect is reported, never converted into a pass.
"""
import hashlib
import os
from pathlib import Path
import tempfile

from utils.source_identity import attest_module_source

attest_module_source(__file__)


# Bound the transient triangle buffers, including float64 cross products.
_FACE_CHUNK = 65536


def _face_blocks(mesh):
    import numpy as np
    vertices = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces)
    for start in range(0, len(faces), _FACE_CHUNK):
        section = slice(start, start + _FACE_CHUNK)
        yield section, vertices[faces[section]]


def nondegenerate_mask(mesh):
    """Apply the same height and oriented-box predicate as Trimesh on each face."""
    import numpy as np
    from trimesh import triangles
    keep = np.empty(len(mesh.faces), dtype=bool)
    for section, block in _face_blocks(mesh):
        keep[section] = triangles.nondegenerate(block)
    return keep


def signed_volume(mesh):
    """Compute Trimesh's volume integral without allocating its moment and inertia arrays."""
    import numpy as np
    from trimesh import triangles
    # Keep the original order and one float64 reduction. Summing subtotals can
    # alter near-threshold fragment decisions, especially for translated parts.
    terms = np.empty(len(mesh.faces), dtype=np.float64)
    for section, block in _face_blocks(mesh):
        x_sum = block[:, 0, 0] + block[:, 1, 0] + block[:, 2, 0]
        terms[section] = triangles.cross(block)[:, 0] * x_sum
    return float(terms.sum() / 6.0)


def _read_stl(path):
    """Collapse exact binary duplicates before Trimesh expands the coordinates to float64."""
    import numpy as np
    import trimesh
    from trimesh.exchange import stl

    path = Path(path)
    size = path.stat().st_size
    if size >= 84 + 50 * FACE_BATCH_SIZE:
        # Trimesh links the mesh, visuals and query helpers in cycles. NumPy's
        # large buffers do not count towards Python's object GC thresholds.
        # Reclaim previous stages before allocating the next large mesh.
        import gc
        gc.collect()
    if path.suffix.lower() == ".stl" and size > 84 + 50 * _FACE_CHUNK:
        try:
            with path.open("rb") as source:
                data = stl.load_stl_binary(source)
        except stl.HeaderError:
            pass  # ASCII and other variants use the regular loader.
        else:
            # load_mesh() returns a fresh copy with face normals derived
            # from the merged coordinates. Do not retain the STL normal cache.
            data.pop("face_normals", None)
            vertices = data.pop("vertices")
            if not np.isfinite(vertices).all():
                raise ValueError("Mesh has non-finite coordinates")
            # Every binary STL facet has three explicit corners. Reuse only
            # byte-identical coordinates in first-seen order. The usual merge
            # still runs afterwards with the installed precision and normals.
            corners = np.ascontiguousarray(vertices)
            records = corners.view(np.dtype((np.void, corners.dtype.itemsize * 3))).reshape(-1)
            _, first, inverse = trimesh.grouping.unique_ordered(
                records, return_index=True, return_inverse=True)
            data["vertices"] = corners[first]
            data["faces"] = inverse.reshape(-1, 3)
            return trimesh.Trimesh(**data, process=False)
    return trimesh.load_mesh(path, process=False)


def _load_stl(path):
    import numpy as np
    import trimesh
    mesh = _read_stl(path)
    if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces) or not np.isfinite(mesh.vertices).all():
        raise ValueError('Mesh is empty or has non-finite coordinates')
    # Merge serialized shared vertices, without silently dropping bad input.
    mesh.process(validate=False)
    return mesh


def _report(mesh, expected_bbox=None):
    import numpy as np
    reasons = []
    if not len(mesh.faces) or not np.isfinite(mesh.vertices).all():
        raise ValueError('Mesh is empty or has non-finite coordinates')
    degenerate = int((~nondegenerate_mask(mesh)).sum())
    duplicate = int((~mesh.unique_faces()).sum())
    volume = signed_volume(mesh)
    counts = np.bincount(mesh.edges_unique_inverse)
    boundary = int((counts == 1).sum())
    nonmanifold = int((counts > 2).sum())
    del counts
    # The edge index, winding check and connectivity graph each allocate
    # several arrays with three rows per face. Release finished intermediates.
    mesh._cache.clear(exclude=["edges", "edges_sorted", "face_normals", "vertex_normals"])
    watertight = bool(mesh.is_watertight)
    winding = bool(mesh.is_winding_consistent)
    mesh._cache.clear(exclude=["edges", "face_normals", "vertex_normals"])
    components = int(mesh.body_count)
    bbox = mesh.extents.tolist()
    if not watertight: reasons.append('mesh_not_watertight')
    if nonmanifold: reasons.append('non_manifold_edges')
    if degenerate: reasons.append('degenerate_faces')
    if duplicate: reasons.append('duplicate_faces')
    if not winding: reasons.append('inconsistent_face_winding')
    if volume <= 0: reasons.append('non_positive_or_inverted_volume')
    if components != 1: reasons.append('disconnected_components')
    if expected_bbox is not None:
        expected = np.asarray(expected_bbox, dtype=float)
        if expected.shape != (3,) or not np.isfinite(expected).all() or (expected <= 0).any():
            reasons.append('invalid_expected_bounding_box')
        elif not np.allclose(mesh.extents, expected, rtol=0, atol=0.05):
            reasons.append('bounding_box_mismatch')
    return {'ok': not reasons, 'watertight': watertight, 'winding_consistent': winding,
            'boundary_edges': boundary, 'non_manifold_edges': nonmanifold,
            'degenerate_faces': degenerate, 'duplicate_faces': duplicate,
            'inverted_normals': 0 if winding and volume > 0 else None,
            'self_intersections': None, 'self_intersection_check': 'not_performed',
            'disconnected_components': components, 'bbox': bbox, 'volume_mm3': volume,
            'vertex_count': len(mesh.vertices), 'triangle_count': len(mesh.faces),
            'reject_reasons': reasons}


def inspect_stl(path, expected_bbox=None):
    """Read-only validation of the exact file passed to downstream tools."""
    path = Path(path)
    try:
        mesh = _load_stl(path)
        report = _report(mesh, expected_bbox)
        del mesh
        with path.open('rb') as source:
            digest = hashlib.file_digest(source, 'sha256').hexdigest()
        return {**report, 'stl_sha256': digest}
    except (OSError, ValueError, TypeError, AttributeError, IndexError) as exc:
        return {'ok': False, 'reject_reasons': ['mesh_unreadable'],
                'error': f'{type(exc).__name__}: {exc}'}


def finalize_generated_stl(path, expected_bbox=None):
    """Clean after STL float32 serialization, then verify another disk read."""
    import numpy as np
    path = Path(path)
    mesh = _load_stl(path)
    bounds_before = mesh.bounds.copy()
    faces_before = len(mesh.faces)
    nondegenerate = nondegenerate_mask(mesh)
    removed_degenerate = int((~nondegenerate).sum())
    mesh.update_faces(nondegenerate)
    unique = mesh.unique_faces()
    removed_duplicate = int((~unique).sum())
    mesh.update_faces(unique)
    del nondegenerate, unique
    mesh.remove_unreferenced_vertices()
    if not len(mesh.faces) or not np.allclose(mesh.bounds, bounds_before, rtol=0, atol=1e-6):
        raise ValueError('Mesh cleanup would empty or change the specimen envelope')
    if removed_degenerate or removed_duplicate:
        # Publish only a verified serialized candidate, not an in-memory verdict.
        descriptor, temporary = tempfile.mkstemp(prefix='.mesh-clean-', suffix='.stl', dir=path.parent)
        os.close(descriptor)
        try:
            mesh.export(temporary)
            del mesh
            checked = inspect_stl(temporary, expected_bbox)
            if not checked['ok']:
                raise ValueError(f"Generated STL remains invalid: {checked['reject_reasons']}")
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    else:
        del mesh
    checked = inspect_stl(path, expected_bbox)
    if not checked['ok']:
        raise ValueError(f"Generated STL remains invalid: {checked['reject_reasons']}")
    return {'schema': 'serialized_mesh_cleanup.v1', 'faces_before': faces_before,
            'removed_degenerate_faces': removed_degenerate, 'removed_duplicate_faces': removed_duplicate,
            'final_validation': checked}


DIRECT_FACE_LIMIT = 2_000_000
FACE_BATCH_SIZE = 500_000
PRINTABILITY_FACE_LIMIT = 4_000_000


def inspection_mode(face_count):
    if face_count > PRINTABILITY_FACE_LIMIT:
        return "over_limit"
    return "batched" if face_count > DIRECT_FACE_LIMIT else "direct"


def compact_crop_planes(mesh, face_limit=DIRECT_FACE_LIMIT):
    """Retriangulate only flat interior vertex fans on the six clipping planes.

    Each replacement uses the identical oriented boundary on the exact plane.
    Curved facets, rim vertices and coordinates never move. An irreducible
    mesh remains subject to the original printability limit.
    """
    import numpy as np
    if len(mesh.faces) <= face_limit:
        return 0
    from math import hypot
    from trimesh.constants import tol

    def valid_triangle(x, y, a, b, c, d, sign):
        # Positive area alone admits almost collinear diagonals. Require the
        # shortest altitude to clear the same tolerance as the STL inspector.
        ax, ay, bx, by = a - x, b - y, c - x, d - y
        twice_area = sign * (ax * by - ay * bx)
        return twice_area > tol.merge * max(hypot(ax, ay), hypot(bx, by), hypot(c - a, d - b))

    before = len(mesh.faces)
    bounds = mesh.bounds.copy()
    for _ in range(4):
        faces = mesh.faces
        vertices = mesh.vertices
        incidence = np.bincount(faces.ravel(), minlength=len(vertices))
        remove = np.zeros(len(faces), dtype=bool)
        replacements = []
        removed_pairs = 0
        for axis in range(3):
            for bound in bounds[:, axis]:
                on_plane = vertices[:, axis] == bound
                flat_ids = np.flatnonzero(on_plane[faces].all(axis=1))
                stars = {}
                for fid, face in zip(flat_ids.tolist(), faces[flat_ids].tolist()):
                    for i, vertex in enumerate(face):
                        stars.setdefault(vertex, []).append((fid, face[(i+1)%3], face[(i+2)%3]))
                for center, star in stars.items():
                    if len(star) != incidence[center] or any(remove[f] for f, _, _ in star):
                        continue
                    if not 3 <= len(star) <= 16:
                        continue
                    successors = {a:b for _, a, b in star}
                    ring = [star[0][1]]
                    while len(ring) <= len(star):
                        nxt = successors.get(ring[-1])
                        if nxt is None or nxt in ring:
                            break
                        ring.append(nxt)
                    if len(ring) != len(star) or successors.get(ring[-1]) != ring[0]:
                        continue
                    # Positive fan areas put every replacement triangle inside
                    # the original simple polygon with unchanged winding.
                    xy = vertices[ring][:, [(axis+1)%3,(axis+2)%3]].tolist()
                    sign = 1 if bound == bounds[1,axis] else -1
                    for j in range(len(ring)):
                        pts = xy[j:] + xy[:j]
                        x, y = pts[0]
                        if all(valid_triangle(x, y, a, b, c, d, sign)
                               for (a,b),(c,d) in zip(pts[1:-1],pts[2:])):
                            ordered = ring[j:] + ring[:j]
                            replacements.extend((ordered[0],a,b) for a,b in zip(ordered[1:-1],ordered[2:]))
                            for fid, _, _ in star:
                                remove[fid] = True
                            removed_pairs += 1
                            break
                    if len(faces)-2*removed_pairs <= face_limit:
                        break
                if len(faces)-2*removed_pairs <= face_limit:
                    break
            if len(faces)-2*removed_pairs <= face_limit:
                break
        if not replacements:
            break
        mesh.faces = np.concatenate((faces[~remove], np.asarray(replacements, dtype=faces.dtype)))
        mesh.remove_unreferenced_vertices()
        if len(mesh.faces) <= face_limit:
            break
    return before-len(mesh.faces)


def conform_crop_edges(mesh):
    """Subdivide a crop-plane edge only when its reverse already consists of two exact segments.

    Clipping the grid can collapse a triangle into a straight line. Removing
    that face leaves the two adjacent tessellations with a T-junction. Keep
    every vertex and the same triangle surface, without interpolating, snapping
    or filling an opening. The serialized mesh still requires full inspection.
    """
    from collections import defaultdict

    import numpy as np

    faces, vertices = mesh.faces, mesh.vertices
    bounds = mesh.bounds
    # Every incident triangle is included, even those outside the crop plane.
    # Restrict the edge sort to the box boundary for large specimens.
    on_box = ((vertices == bounds[0]) | (vertices == bounds[1])).any(axis=1)
    ids = np.flatnonzero(on_box[faces].sum(axis=1) >= 2)
    if not len(ids):
        return 0
    ring = faces[ids]
    a = ring.ravel()
    b = np.roll(ring, -1, axis=1).ravel()
    at = np.flatnonzero(on_box[a] & on_box[b])
    same_plane = ((vertices[a[at]] == vertices[b[at]]) &
                  ((vertices[a[at]] == bounds[0]) | (vertices[a[at]] == bounds[1]))).any(axis=1)
    at = at[same_plane]
    keys = np.minimum(a[at], b[at]).astype(np.int64) * len(vertices) + np.maximum(a[at], b[at])
    _, first, count = np.unique(keys, return_index=True, return_counts=True)
    if np.any(count > 2):
        return 0
    boundary = at[first[count == 1]]
    if not len(boundary):
        return 0
    outgoing = defaultdict(list)
    for edge in boundary:
        outgoing[a[edge]].append(b[edge])
    splits = {}
    for edge in boundary:
        u, v = a[edge], b[edge]
        if len(outgoing[v]) != 1 or len(outgoing[u]) != 1:
            continue
        mid = outgoing[v][0]
        if outgoing[mid] != [u]:
            continue
        # The three points must lie on one axis-aligned line, with mid
        # strictly between its neighbours. No tolerance for a physical gap.
        xyz = vertices[[u, mid, v]]
        if np.count_nonzero(np.ptp(xyz, axis=0)) != 1:
            continue
        if not np.any((xyz[1] - xyz[0]) * (xyz[1] - xyz[2]) < 0):
            continue
        face = ids[edge // 3]
        tip = faces[face, (edge + 2) % 3]
        if tip == mid or face in splits:
            return 0  # ambiguous subdivision
        splits[face] = ((u, mid, tip), (mid, v, tip))
    if splits:
        result = np.empty((len(faces) + len(splits), 3), dtype=faces.dtype)
        result[:len(faces)] = faces
        for i, (face, halves) in enumerate(splits.items(), start=len(faces)):
            result[face], result[i] = halves
        mesh.faces = result
    return len(splits)
