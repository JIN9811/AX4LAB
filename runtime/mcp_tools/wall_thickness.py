"""Deterministic, fail-closed thickness inspection of the generated STL.

Normal-ray chords measure the actual mesh, not the nominal wall parameter.
This is a sampled engineering check, not a certified global minimum proof.
"""
from pathlib import Path
import hashlib
import math


def _bounded_normal_chords(mesh, indices, limit, *, tree=None, offset=0):
    """First hits on short inward segments; no hit gives a lower bound of limit."""
    import numpy as np
    if tree is None:
        tree = mesh.triangles_tree
    triangles = mesh.triangles
    results = []
    for index in indices:
        origin = mesh.triangles_center[index]
        direction = -mesh.face_normals[index]
        end = origin + direction * limit
        bounds = np.concatenate([np.minimum(origin, end)-1e-7, np.maximum(origin, end)+1e-7])
        candidates = np.asarray([offset+i for i in tree.intersection(bounds) if offset+i != index], dtype=int)
        if not len(candidates):
            results.append(limit)
            continue
        tri = triangles[candidates]
        e1, e2 = tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0]
        p = np.cross(direction, e2)
        det = np.einsum("ij,ij->i", e1, p)
        valid = np.abs(det) > 1e-12
        inv = np.divide(1.0, det, out=np.zeros_like(det), where=valid)
        tvec = origin-tri[:, 0]
        u = np.einsum("ij,ij->i", tvec, p)*inv
        q = np.cross(tvec, e1)
        v = (q @ direction)*inv
        distance = np.einsum("ij,ij->i", e2, q)*inv
        hits = distance[valid & (u >= -1e-8) & (v >= -1e-8) & (u+v <= 1+1e-8)
                        & (distance > 1e-7) & (distance <= limit)]
        results.append(float(hits.min()) if len(hits) else limit)
    return np.asarray(results)


def _batched_normal_chords(mesh, indices, limit):
    """Query each global sample against every partition, not just its own."""
    import numpy as np
    import trimesh
    from mcp_tools.mesh_quality import FACE_BATCH_SIZE

    nearest = np.full(len(indices), limit, dtype=float)
    for start in range(0, len(mesh.faces), FACE_BATCH_SIZE):
        tree = trimesh.triangles.bounds_tree(mesh.triangles[start:start + FACE_BATCH_SIZE])
        try:
            widths = _bounded_normal_chords(mesh, indices, limit, tree=tree, offset=start)
            np.minimum(nearest, widths, out=nearest)
        finally:
            tree.close()
    return nearest


def inspect_wall_thickness(stl_path, minimum_mm=0.4, *, max_samples=4096, exclude_crop=True):
    minimum_mm = float(minimum_mm)
    if not math.isfinite(minimum_mm) or minimum_mm <= 0:
        raise ValueError("minimum wall thickness must be positive and finite")
    report = {"schema": "mesh_wall_thickness.v1", "status": "unverified",
              "required_minimum_mm": minimum_mm, "method": "interior_normal_ray_chords",
              "limitation": "Deterministic surface sampling; not a certified global minimum. "
                            + ("Crop faces excluded. " if exclude_crop else "Crop faces included. ")
                            + "No hit within search limit is a lower bound.",
              "search_limit_mm": max(4*minimum_mm, 1.6)}
    try:
        import numpy as np
        from mcp_tools.mesh_quality import _load_stl, inspection_mode
        path = Path(stl_path)
        with path.open("rb") as stream:
            report["stl_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        mesh = _load_stl(path)
        mode = inspection_mode(len(mesh.faces))
        if mode == "over_limit":
            return {**report, "reason": "mesh_face_budget_exceeded"}
        if not mesh.is_watertight or not mesh.is_winding_consistent:
            return {**report, "reason": "closed_consistently_oriented_mesh_required"}
        mesh._cache.clear(exclude=["face_normals", "vertex_normals"])
        centers = mesh.triangles_center
        # An inward ray near the crop rim may hit the crop end, rather than
        # the opposite sheet surface. Measure the interior wall, not rim length.
        report["excluded_crop_band_mm"] = minimum_mm if exclude_crop else 0
        on_crop = np.any((centers-mesh.bounds[0] <= minimum_mm)
                         | (mesh.bounds[1]-centers <= minimum_mm), axis=1)
        indices = np.flatnonzero(~on_crop) if exclude_crop else np.arange(len(centers))
        if len(indices) == 0:
            return {**report, "reason": "no_interior_sheet_faces"}
        if len(indices) > max_samples:
            rng = np.random.default_rng(0)
            area = mesh.area_faces[indices]
            indices = np.sort(rng.choice(indices, size=max_samples, replace=False, p=area / area.sum()))
        # Keep the global area-weighted sample order and rejection thresholds.
        staged = (_batched_normal_chords(mesh, indices, report["search_limit_mm"])
                  if mode == "batched" else None)
        chunks = []
        for start in range(0, len(indices), 128):
            batch = indices[start:start + 128]
            chunks.append(staged[start:start + 128] if staged is not None else
                          _bounded_normal_chords(mesh, batch, report["search_limit_mm"]))
            current = chunks[-1]
            if np.any(np.isfinite(current) & (current > 0) & (current < minimum_mm)):
                measured_values = np.concatenate(chunks)
                valid = measured_values[np.isfinite(measured_values) & (measured_values > 0)]
                return {**report, "status": "fail", "minimum_sampled_mm": float(valid.min()),
                        "sample_count": len(measured_values), "early_rejection": True,
                        "thin_samples": [centers[idx].tolist() + [float(width)]
                                         for idx, width in zip(batch, current)
                                         if 0 < width < minimum_mm][:128],
                        "fraction_below_minimum": float(np.mean(valid < minimum_mm))}
        values = np.concatenate(chunks)
        if not np.all(np.isfinite(values) & (values > 0)):
            return {**report, "reason": "incomplete_ray_measurements", "sample_count": len(values)}
        measured = float(values.min())
        return {**report, "status": "pass" if measured >= minimum_mm else "fail",
                "minimum_sampled_mm": measured, "sample_count": len(values),
                "fraction_below_minimum": float(np.mean(values < minimum_mm))}
    except (ImportError, OSError, ValueError, TypeError) as exc:
        return {**report, "reason": f"measurement_unavailable:{type(exc).__name__}"}


def preflight_probe():
    """Share one exact measurement between the shape and process rules.

    This callable belongs to a single manufacturing check. The path alone
    cannot identify a measurement. Neither incoming reports nor earlier
    checks can supply a cached answer.
    """
    from copy import deepcopy
    from utils.mesh_evidence import fingerprint
    from utils.printing_requirements import file_digest

    previous = None

    def probe(stl_path, minimum_mm, *, exclude_crop=True):
        nonlocal previous
        path = Path(stl_path)
        params = (path, float(minimum_mm), exclude_crop)
        try:
            before = fingerprint(path.stat())
            if previous is not None:
                args, version, result = previous
                if (args == params and before == version
                        and file_digest(path) == result["stl_sha256"] and fingerprint(path.stat()) == before):
                    return deepcopy(result)
        except OSError:
            before = None
        previous = None
        measured = inspect_wall_thickness(path, minimum_mm, exclude_crop=exclude_crop)
        if before and measured.get("status") in {"pass", "fail"} and measured.get("stl_sha256"):
            try:
                if fingerprint(path.stat()) == before:
                    previous = (params, before, deepcopy(measured))
            except OSError:
                pass
        return measured

    return probe
