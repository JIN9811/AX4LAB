"""Finite-domain fields: rotate sampling coordinates, close the crop, inspect STL."""
from utils.source_identity import attest_module_source
import math

attest_module_source(__file__)


MAX_GRID_POINTS = 4_251_528  # Includes the two closure samples on each axis.
MAX_PROVIDER_GRID_POINTS = 9_000_000  # Bounded opt-in for installed, measured providers.


def validate_grid_shape(shape, *, max_points=MAX_GRID_POINTS):
    if type(max_points) is not int or not 8 <= max_points <= MAX_PROVIDER_GRID_POINTS:
        raise ValueError('Invalid sampling budget')
    if (not isinstance(shape, (list, tuple)) or len(shape) != 3 or
            any(type(n) is not int or n < 2 for n in shape)):
        raise ValueError("Sampling grid requires three integer axis counts >= 2")
    if math.prod(n + 2 for n in shape) > max_points:
        raise ValueError(f"Required grid {shape} exceeds numerical resource budget; "
                         "increase minimum thickness or reduce dimensions")
    return tuple(shape)


def create_grid(request, shape=None, *, max_points=MAX_GRID_POINTS):
    import numpy as np
    size = np.asarray(request["specimen_size_mm"], dtype=float)
    shape = validate_grid_shape(shape if shape is not None else [request["resolution"]] * 3,
                                max_points=max_points)
    axes = [np.linspace(-extent / 2, extent / 2, n) for extent, n in zip(size, shape)]
    world = np.meshgrid(*axes, indexing="ij")
    x, y, z = np.deg2rad(request["orientation_deg"])
    rx = np.array([[1, 0, 0], [0, np.cos(x), -np.sin(x)], [0, np.sin(x), np.cos(x)]])
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rz = np.array([[np.cos(z), -np.sin(z), 0], [np.sin(z), np.cos(z), 0], [0, 0, 1]])
    rotation = rz @ ry @ rx
    # Inverse rotation samples an actively rotated object in the fixed world box.
    local = np.einsum("ji,j...->i...", rotation, np.asarray(world))
    return {"x": local[0], "y": local[1], "z": local[2], "world_x": world[0], "world_y": world[1],
            "world_z": world[2], "spacing_mm": (size / (np.asarray(shape) - 1)).tolist(),
            "bounds_mm": [-size / 2, size / 2], "shape": shape, "units": "mm"}


def mesh_field(grid, result, stl_path):
    import numpy as np
    import trimesh
    from skimage.measure import marching_cubes
    if not isinstance(result, dict) or not {"field", "units", "bounds_mm", "method"} <= set(result):
        raise ValueError("Provider field requires units, bounds_mm and method metadata")
    if result["units"] not in {"mm", "dimensionless"} or not isinstance(result["method"], str) or not result["method"]:
        raise ValueError("Invalid field units or method")
    field = np.asarray(result["field"], dtype=np.float32)
    if field.shape != grid["shape"] or not np.isfinite(field).all() or not np.any(field < 0):
        raise ValueError("Provider field must be finite, shape-compatible and nonempty")
    if not np.array_equal(np.asarray(result["bounds_mm"]), np.asarray(grid["bounds_mm"])):
        raise ValueError("Provider bounds do not match sampled domain")
    spacing = np.asarray(grid["spacing_mm"])
    bounds = np.asarray(grid["bounds_mm"])
    from mcp_tools.mesh_quality import unique_face_mask

    def extract(offset=0.):
        padded = np.pad(field+offset, 1, constant_values=max(1., float(field.max())+offset))
        vertices, faces, _, _ = marching_cubes(padded, level=0, spacing=spacing, gradient_direction="descent")
        vertices += bounds[0] - spacing
        vertices = np.clip(vertices, bounds[0], bounds[1])
        # Snap only float32-roundoff distance from a grid plane before STL welding.
        planes = np.round((vertices - bounds[0]) / spacing) * spacing + bounds[0]
        vertices = np.where(np.abs(vertices - planes) <= np.finfo(np.float32).eps * (bounds[1] - bounds[0]), planes, vertices)
        candidate = trimesh.Trimesh(vertices=vertices.astype(np.float32), faces=faces, process=True)
        candidate.update_faces(candidate.nondegenerate_faces())
        candidate.update_faces(unique_face_mask(candidate))
        candidate.remove_unreferenced_vertices()
        return candidate
    mesh=extract()
    level_offset=0.
    if not mesh.is_watertight and (result.get('regularize_nodal_zero_level') is True
                                  or result.get('regularize_ring_zero_level') is True):
        # Nodal or capsule/ring intersections on sample planes can collapse faces
        # during float32 STL welding. One bounded field-level perturbation avoids
        # that degeneracy; never smooth, fill holes, or relax downstream checks.
        tolerance=2*np.finfo(np.float32).eps*float(np.max(bounds[1]-bounds[0]))
        candidate=extract(tolerance)
        if candidate.is_watertight:
            mesh=candidate
            level_offset=float(tolerance)
    mesh.export(stl_path)
    metadata = {key: value for key, value in result.items() if key not in {"field", "bounds_mm"}}
    metadata.update(field_bounds_mm=bounds.tolist(), spacing_mm=spacing.tolist(),
                    numerical_field_offset=level_offset,
                    grid_shape=list(grid["shape"]),
                    sampled_solid_fraction=float(np.count_nonzero(field < 0) / field.size),
                    sampling="uniform_finite_domain", boundary_closure="one_voxel_padding_clamped_to_domain",
                    orientation="active_xyz_degrees_RzRyRx_before_clipping")
    return metadata


BOUNDARY_FRAGMENT_MAX_FRACTION = .001


def cleanup_boundary_fragments(stl_path, specimen_size_mm, *, writer_check=None, inspection=None):
    """Opt-in removal of tiny detached crop pieces, never a general mesh repair.

    Keep the retained body's triangles exactly as serialized. A closed internal
    shell can represent a designed void; neither it nor an invalid mesh is eligible.
    The caller archives the original STL before calling and validates the result.
    """
    import numpy as np
    from mcp_tools.mesh_quality import SerializedInspection, _load_stl, signed_volume
    report = dict(policy='tiny_boundary_fragments_v1',
                  max_removed_volume_fraction=BOUNDARY_FRAGMENT_MAX_FRACTION,
                  removed_components=0, removed_volume_mm3=0., removed_volume_fraction=0.,
                  removed_bounds_mm=[], status='unchanged')
    if inspection is None:
        inspection = SerializedInspection()
    if inspection.report is not None:
        if not inspection.matches(stl_path):
            raise ValueError("Original STL changed after writer validation")
        checked = inspection.report
    elif writer_check is None:
        checked = inspection.read(stl_path)
    else:
        # Compatibility with callers providing only the original writer report.
        import hashlib
        with open(stl_path, "rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != writer_check["stl_sha256"]:
                raise ValueError("Original STL changed after writer validation")
        checked = writer_check
    if checked['ok']:
        return report
    if set(checked['reject_reasons']) != {'disconnected_components'}:
        return {**report, 'status':'ineligible_mesh_checks'}
    mesh = inspection.mesh if inspection.mesh is not None else _load_stl(stl_path)
    inspection.mesh = None
    parts = mesh.split(only_watertight=False, repair=False)
    original_bounds = mesh.bounds
    del mesh
    # split() is edge-connected; the validator is vertex-connected. A mismatch
    # can mean a small part is attached at a vertex, not a detached crop speck.
    if len(parts) != checked['disconnected_components']:
        return {**report, 'status':'ambiguous_connectivity'}
    if len(parts) < 2 or any(not p.is_watertight or not p.is_winding_consistent for p in parts):
        return {**report, 'status':'ineligible_components'}
    ranked = sorted(((signed_volume(p), p) for p in parts), key=lambda pair: pair[0], reverse=True)
    if any(not np.isfinite(volume) or volume <= 0 for volume, _ in ranked):
        return {**report, 'status':'ineligible_components'}
    volumes, components = zip(*ranked)
    retained, fragments = components[0], components[1:]
    half = np.asarray(specimen_size_mm)/2
    # STL coordinates are float32; compare their exact serialized planes, not
    # a spatial tolerance which could classify an interior piece as boundary.
    boundary = np.array([-half,half], dtype=np.float32).astype(np.float64)
    if not np.array_equal(retained.bounds, original_bounds):
        return {**report, 'status':'would_change_envelope'}
    if any(not np.any(p.bounds == boundary) for p in fragments):
        return {**report, 'status':'interior_components'}
    removed = float(sum(volumes[1:]))
    fraction = removed / float(sum(volumes))
    if fraction > BOUNDARY_FRAGMENT_MAX_FRACTION:
        return {**report, 'status':'fragment_budget_exceeded'}
    retained.export(stl_path)
    return {**report, 'status':'removed', 'removed_components':len(fragments),
            'removed_volume_mm3':removed, 'removed_volume_fraction':fraction,
            'removed_bounds_mm':[p.bounds.tolist() for p in fragments]}


def validate_mesh(stl_path, specimen_size_mm, *, inspection=None):
    import numpy as np
    from mcp_tools.mesh_quality import inspect_with_mesh
    if inspection is not None and inspection.matches(stl_path):
        # Preserve the original writer report and its independent rejection list.
        checked = dict(inspection.report, reject_reasons=list(inspection.report["reject_reasons"]))
        mesh = inspection.mesh
    else:
        checked, mesh = inspect_with_mesh(stl_path)
    if not checked["ok"]:
        return checked
    half = np.asarray(specimen_size_mm) / 2
    bounds = mesh.bounds
    inside = bool(np.all(bounds[0] >= -half - 1e-5) and np.all(bounds[1] <= half + 1e-5))
    normals = bool(np.isfinite(mesh.face_normals).all() and np.allclose(np.linalg.norm(mesh.face_normals, axis=1), 1.))
    volume = checked["volume_mm3"]
    if not inside:
        checked["reject_reasons"].append("outside_specimen_bounds")
    if not normals:
        checked["reject_reasons"].append("invalid_normals")
    if not np.isfinite(volume) or volume > float(np.prod(half * 2)) + 1e-4:
        checked["reject_reasons"].append("invalid_volume")
    return {**checked, "ok": not checked["reject_reasons"], "bounds_mm": bounds.tolist(),
            "component_count": checked["disconnected_components"], "within_envelope": inside,
            "normals_finite_unit": normals, "stl_reload": "passed", "self_intersections": "unchecked",
            "physical_printability": "unchecked", "mechanical_properties": "unchecked",
            "wall_thickness": "unchecked", "periodic_boundary": "unchecked"}
