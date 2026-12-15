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


def _load_stl(path):
    import numpy as np
    import trimesh
    mesh = trimesh.load_mesh(path, process=False)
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
    counts = np.bincount(mesh.edges_unique_inverse)
    boundary = int((counts == 1).sum())
    nonmanifold = int((counts > 2).sum())
    degenerate = int((~mesh.nondegenerate_faces()).sum())
    duplicate = int((~mesh.unique_faces()).sum())
    watertight = bool(mesh.is_watertight)
    winding = bool(mesh.is_winding_consistent)
    volume = float(mesh.volume)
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
        return {**report, 'stl_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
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
    nondegenerate = mesh.nondegenerate_faces()
    removed_degenerate = int((~nondegenerate).sum())
    mesh.update_faces(nondegenerate)
    unique = mesh.unique_faces()
    removed_duplicate = int((~unique).sum())
    mesh.update_faces(unique)
    mesh.remove_unreferenced_vertices()
    if not len(mesh.faces) or not np.allclose(mesh.bounds, bounds_before, rtol=0, atol=1e-6):
        raise ValueError('Mesh cleanup would empty or change the specimen envelope')
    if removed_degenerate or removed_duplicate:
        # Publish only a verified serialized candidate, not an in-memory verdict.
        descriptor, temporary = tempfile.mkstemp(prefix='.mesh-clean-', suffix='.stl', dir=path.parent)
        os.close(descriptor)
        try:
            mesh.export(temporary)
            checked = inspect_stl(temporary, expected_bbox)
            if not checked['ok']:
                raise ValueError(f"Generated STL remains invalid: {checked['reject_reasons']}")
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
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
