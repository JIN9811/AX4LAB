"""Validated deterministic geometry requests and immutable, host-owned artifacts."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re

from workspaces.fields import normalize_fields
from .catalog import DesignCatalog, parameter_schema
from .dimensions import normalize_size, OMITTED
from .meshing import MAX_GRID_POINTS, validate_grid_shape
from .profile_reference import FIELDS as PROFILE_FIELDS, profile_reference
from utils.source_identity import attest_module_source, verify_loaded_source

attest_module_source(__file__)


REQUEST_SCHEMA = "ax4lab.geometry_request.v1"
ENGINE_VERSION = "1.0.0"
MAX_RESOLUTION = 160
_KEYS = {"schema", "module_id", "geometry_id", "provider_version", "representation", "parameters",
         "specimen_size_mm", "orientation_deg", "quality", "resolution", "seed", "boundary_cleanup"}
_IDENTITY_KEYS = {"run_id", "candidate_id", "specimen_id", "experiment_id", "job_id"}
_LOADED_SOURCES = {}


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def request_sha256(normalized):
    return hashlib.sha256(canonical_json(normalized).encode()).hexdigest()


def _vector(value, name, *, positive=False):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{name} must contain three numbers")
    try:
        invalid = any(isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) or
                      (positive and not .001 <= x <= 1000) for x in value)
    except OverflowError:
        invalid = True
    if invalid:
        raise ValueError(f"{name} must contain finite {'positive ' if positive else ''}numbers")
    return [float(x) if x else 0.0 for x in value]


def normalize_request(request: dict, catalog: DesignCatalog, *, check_sampling=True) -> dict:
    if not isinstance(request, dict) or set(request) - _KEYS:
        raise ValueError("Unknown geometry request keys")
    if request.get("schema", REQUEST_SCHEMA) != REQUEST_SCHEMA:
        raise ValueError("Unsupported geometry request schema")
    if type(request.get("boundary_cleanup", False)) is not bool:
        raise ValueError("boundary_cleanup must be boolean")
    record = catalog.resolve(request.get("module_id"), request.get("geometry_id"), request.get("provider_version"))
    descriptor = record["descriptor"]
    representation = request.get("representation", descriptor["default_representation"])
    if representation not in descriptor["representations"]:
        raise ValueError("Unsupported representation")
    fields, defaults = parameter_schema(descriptor, representation)
    supplied = request.get("parameters", {})
    if descriptor.get("engine") != "legacy_gyroid":
        _pin_sources(record)
        migrate = _load_provider_namespace(record).get("migrate_parameters")
        if migrate is not None:
            if not callable(migrate):
                raise ValueError("Provider migrate_parameters must be callable")
            supplied = migrate(deepcopy(supplied), deepcopy(fields), deepcopy(defaults))
    parameters = normalize_fields(fields, defaults, supplied)
    for field in fields:
        if field["type"] == "number":
            parameters[field["key"]] = float(parameters[field["key"]])
        elif field["type"] == "vector":
            parameters[field["key"]] = [float(x) for x in parameters[field["key"]]]
    size = normalize_size(descriptor, parameters, request.get("specimen_size_mm", OMITTED))
    orientation = _vector(request.get("orientation_deg", [0, 0, 0]), "orientation_deg")
    if descriptor.get("dimension_mode") == "annular" and orientation[:2] != [0, 0]:
        raise ValueError("Annular geometry supports z orientation only")
    quality = request.get("quality", "final")
    if not isinstance(quality, str) or quality not in {"preview", "final"}:
        raise ValueError("quality must be preview or final")
    module = next(m for m in catalog.modules if m["id"] == record["module_id"])
    action = "generate" if quality == "final" else "preview"
    if action not in module["descriptor"]["actions"]:
        raise ValueError(f"Module does not support requested action: {action}")
    resolution = request.get("resolution", 48 if quality == "preview" else 128)
    if type(resolution) is not int or not 16 <= resolution <= MAX_RESOLUTION:
        raise ValueError(f"resolution must be an integer in [16, {MAX_RESOLUTION}]")
    seed = request.get("seed", descriptor.get("default_seed"))
    if seed is not None and (type(seed) is not int or not 0 <= seed <= 2**32 - 1):
        raise ValueError("seed must be a uint32 integer")
    if (descriptor.get("stochastic", False) or parameters.get("defect_ratio", 0) > 0) and seed is None:
        raise ValueError("seed is required for stochastic geometry")
    if descriptor.get("engine") == "legacy_gyroid" and representation == "sheet":
        if orientation[:2] != [0, 0]:
            raise ValueError("Legacy Gyroid sheet supports z orientation only")
        if min(size) < 1:
            raise ValueError("Legacy Gyroid requires specimen dimensions >= 1 mm")
        wall, cell = parameters["wall_thickness_mm"], parameters["cell_size_mm"]
        if not 0 < wall < cell / 2:
            raise ValueError("wall_thickness_mm must be below half cell_size_mm")
        cap_count = int(parameters["top_cap_enabled"]) + int(parameters["bottom_cap_enabled"])
        if cap_count * parameters["skin_thickness_mm"] >= size[2]:
            raise ValueError("Combined enabled skin_thickness_mm must be below specimen height")
        from mcp_tools.tpms_geometry import SMOOTH_GYROID_MAX_RESOLUTION, gyroid_sampling_size
        # Base resolution is a GUI input, not the writer's adaptive-grid limit.
        # Use the writer's existing bounded capacity; never silently clamp a
        # required wall sampling grid down to that capacity.
        effective = gyroid_sampling_size(max(size), wall, resolution)
        if effective > SMOOTH_GYROID_MAX_RESOLUTION:
            raise ValueError(f"Gyroid sheet requires {effective} samples per axis; "
                f"adaptive limit is {SMOOTH_GYROID_MAX_RESOLUTION}. "
                "Reduce specimen dimensions or increase target wall thickness.")
    normalized = {"schema": REQUEST_SCHEMA, "module_id": record["module_id"], "geometry_id": record["id"],
            "provider_version": record["version"], "representation": representation,
            "parameters": parameters, "specimen_size_mm": size, "orientation_deg": orientation,
            "quality": quality, "resolution": resolution, "seed": seed}
    # Omitted/false preserves historical normalized requests and their hashes.
    if request.get("boundary_cleanup", False):
        normalized["boundary_cleanup"] = True
    if descriptor.get("engine") != "legacy_gyroid" or representation != "sheet":
        _pin_sources(record)
        preflight = _load_provider_namespace(record).get("preflight")
        if preflight is not None:
            if not callable(preflight):
                raise ValueError("Provider preflight must be callable")
            preflight(deepcopy(normalized))
        if check_sampling:
            _sampling_shape(record, normalized)
    return normalized


def _sampling_shape(record, request):
    hook = _load_provider_namespace(record).get("sampling_shape")
    if hook is None:
        return None
    if not callable(hook):
        raise ValueError("Provider sampling_shape must be callable")
    shape = hook(deepcopy(request))
    strategy = record['descriptor'].get('meshing_strategy', 'dense_field')
    if strategy == 'planar_extrusion':
        from .planar_meshing import validate_planar_shape
        return validate_planar_shape(shape)
    if strategy == 'chunked_field':
        from .chunked_meshing import validate_chunked_shape
        return validate_chunked_shape(shape)
    return validate_grid_shape(shape,
        max_points=record['descriptor'].get('sampling_budget_points',MAX_GRID_POINTS))


def active_design_fields(descriptor, representation, parameters):
    """Return the provider's editable fields at these normalized coordinates."""
    fields, _ = parameter_schema(descriptor, representation)
    active = []
    for field in fields:
        condition = field.get("visible_when")
        if condition:
            value = parameters[condition["field"]]
            if (("equals" in condition and value != condition["equals"])
                    or ("not_equals" in condition and value == condition["not_equals"])
                    or ("in" in condition and value not in condition["in"])):
                continue
        if descriptor.get("parameter_roles", {}).get(field["key"], "design") == "design":
            active.append(field)
    return active


def _sheet_mesh_plan(request):
    """Estimate marching-cubes vertices from sign changes on sparse grid lines.

    A closed triangulated surface has roughly twice as many faces as vertices.
    This is an editor hint only; cropping, topology and cleanup change the count.
    """
    import numpy as np
    from mcp_tools.mesh_quality import inspection_mode, PRINTABILITY_FACE_LIMIT
    from mcp_tools.tpms_geometry import gyroid_field, gyroid_sampling_size, tpms_thickness_level
    size = request["specimen_size_mm"]
    p = request["parameters"]
    wall, cell = p["wall_thickness_mm"], p["cell_size_mm"]
    n = gyroid_sampling_size(max(size), wall, request["resolution"])
    level = tpms_thickness_level(wall_thickness_mm=wall, cell_size_mm=cell)
    # At most 3 * 32² lines, sampled at the writer's actual spacing.
    spans = [np.linspace(0, length, n) for length in size]
    picks = np.linspace(0, n-1, min(n, 32)).round().astype(int)
    rng = np.random.default_rng(request["seed"] or 0)
    crossings = 0
    for axis in range(3):
        coordinates = np.meshgrid(*(span if i == axis else span[picks]
                                    for i, span in enumerate(spans)), indexing="ij", sparse=True)
        centered = [x - length/2 for x, length in zip(coordinates, size)]
        field = gyroid_field(*centered, cell, p["anisotropy_ratio"], math.radians(request["orientation_deg"][2]))
        solid = np.abs(field) <= level
        if p["defect_ratio"]:
            solid &= rng.random(solid.shape) >= p["defect_ratio"]
        skin = p["skin_thickness_mm"]
        if skin > 0 and p["bottom_cap_enabled"]:
            solid |= coordinates[2] <= skin
        if skin > 0 and p["top_cap_enabled"]:
            solid |= coordinates[2] >= size[2] - skin
        crossings += np.count_nonzero(np.diff(solid, axis=axis, prepend=False, append=False))
    count = round(2 * crossings * (n / len(picks))**2)
    return dict(samples_per_axis=n, estimated_triangles=count,
                inspection=inspection_mode(count), limit=PRINTABILITY_FACE_LIMIT)


def describe_request(request, catalog, *, include_layout=False):
    """Describe validated inputs without changing the request or running a job."""
    record=catalog.resolve(request['module_id'],request['geometry_id'],request['provider_version'])
    fields = active_design_fields(record["descriptor"], request["representation"], request["parameters"])
    result = {"active_parameter_keys": [field["key"] for field in fields]}
    if record['descriptor'].get('engine') == 'legacy_gyroid' and request['representation'] == 'sheet':
        result['mesh_plan'] = _sheet_mesh_plan(request)
    if record['descriptor'].get('engine') != 'legacy_gyroid':
        hook=_load_provider_namespace(record).get('describe_parameters')
        if hook is not None:
            if not callable(hook): raise ValueError('Provider describe_parameters must be callable')
            layout=hook(deepcopy(request))
            if not isinstance(layout,dict): raise ValueError('Provider layout must be an object')
            canonical_json(layout)
            result['effective_layout']=layout
        if include_layout:
            namespace=_load_provider_namespace(record)
            hook=namespace.get('layout_mesh')
            if not callable(hook):
                raise ValueError('This geometry does not provide a live placement mesh')
            result['layout_mesh']=hook(deepcopy(request))
            preview=namespace.get('unit_cell_mesh')
            if preview is not None:
                try:
                    if not callable(preview):
                        raise ValueError('Provider unit_cell_mesh must be callable')
                    mesh=preview(deepcopy(request))
                    if not isinstance(mesh,dict):
                        raise ValueError('Provider unit-cell mesh must be an object')
                    canonical_json(mesh)
                    result['unit_cell_mesh']=mesh
                except Exception as exc:
                    result['unit_cell_error']=str(exc) or type(exc).__name__
    return result


def _identity(value):
    if not isinstance(value, dict) or set(value) - _IDENTITY_KEYS - set(PROFILE_FIELDS):
        raise ValueError("Unknown artifact identity keys")
    profile_reference(value)
    if any(not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", item)
           for key, item in value.items() if key in _IDENTITY_KEYS):
        raise ValueError("Invalid artifact identity")
    return deepcopy(value)


def _pin_sources(record):
    shared = {name: digest for name, digest in record["source_files"].items()
              if name.startswith(("workspaces/", "mcp_tools/", "utils/", "environment/"))}
    for name, digest in shared.items():
        if name.endswith(".py"):
            verify_loaded_source(name, digest)
    if _LOADED_SOURCES and shared != _LOADED_SOURCES:
        raise ValueError("Shared numerical source changed; restart worker")
    _LOADED_SOURCES.update(shared)


def _load_provider_namespace(record):
    # Compile exact bytes rather than timestamp-based pyc: installed wrapper edits
    # within the same second must not run stale bytecode under a new fingerprint.
    path = record["provider_path"]
    namespace = {"__name__": "_ax4lab_geometry_" + record["source_fingerprint"], "__file__": str(path)}
    exec(compile(path.read_bytes(), str(path), "exec"), namespace)
    return namespace


def _load_provider(record):
    namespace = _load_provider_namespace(record)
    generate = namespace.get("generate_field")
    if not callable(generate):
        raise ValueError("Provider must export generate_field")
    return generate


def generate_geometry(request: dict, output_dir: Path, *, identity: dict, catalog: DesignCatalog) -> dict:
    normalized = normalize_request(request, catalog)
    identity = _identity(identity)
    record = catalog.resolve(normalized["module_id"], normalized["geometry_id"], normalized["provider_version"])
    _pin_sources(record)
    output_dir = Path(output_dir).absolute()
    if ".." in output_dir.parts or any(path.is_symlink() for path in (output_dir, *output_dir.parents)):
        raise ValueError("Artifact path must not traverse or use symlinks")
    output_dir.mkdir(parents=True, exist_ok=False)
    stl = output_dir / "geometry.stl"
    from .meshing import create_grid, mesh_field, validate_mesh
    from mcp_tools.mesh_quality import SerializedInspection
    inspection = SerializedInspection()
    if record["descriptor"].get("engine") == "legacy_gyroid" and normalized["representation"] == "sheet":
        from .tool_adapter import write_legacy_gyroid
        metadata = write_legacy_gyroid(normalized, stl, inspection=inspection)
    elif record['descriptor'].get('meshing_strategy') == 'planar_extrusion':
        from .planar_meshing import mesh_planar
        metadata = mesh_planar(normalized, _sampling_shape(record, normalized), _load_provider(record), stl)
    elif record['descriptor'].get('meshing_strategy') == 'chunked_field':
        from .chunked_meshing import mesh_chunked
        metadata = mesh_chunked(normalized, _sampling_shape(record, normalized), _load_provider(record), stl)
    else:
        grid = create_grid(normalized, shape=_sampling_shape(record, normalized),
                           max_points=record['descriptor'].get('sampling_budget_points',MAX_GRID_POINTS))
        field = _load_provider(record)(grid, deepcopy(normalized))
        metadata = mesh_field(grid, field, stl)
    provider_validation = metadata.get("validation", {"ok": True, "reject_reasons": [], "status": "not_applicable"})
    if (not isinstance(provider_validation, dict) or type(provider_validation.get("ok")) is not bool or
            not isinstance(provider_validation.get("reject_reasons"), list) or
            any(not isinstance(reason, str) for reason in provider_validation["reject_reasons"])):
        raise ValueError("Invalid provider validation metadata")
    if normalized["quality"] == "final" and not provider_validation["ok"]:
        raise ValueError(f"Provider final validation failed: {provider_validation['reject_reasons']}")
    # Any changed source invalidates the result before publication.
    catalog.resolve(normalized["module_id"], normalized["geometry_id"], normalized["provider_version"])
    _pin_sources(record)
    if normalized.get("boundary_cleanup"):
        import shutil
        from .meshing import cleanup_boundary_fragments
        shutil.copyfile(stl, output_dir / "geometry_original.stl")
        metadata["boundary_cleanup"] = cleanup_boundary_fragments(
            stl, normalized["specimen_size_mm"], inspection=inspection)
    checked = validate_mesh(stl, normalized["specimen_size_mm"], inspection=inspection)
    del inspection
    if not checked["ok"]:
        raise ValueError(f"Generated mesh failed checks: {checked['reject_reasons']}")
    from mcp_tools.mesh_quality import inspection_mode, PRINTABILITY_FACE_LIMIT
    checked["inspection"] = inspection_mode(checked["triangle_count"])
    checked["inspection_limit"] = PRINTABILITY_FACE_LIMIT
    checked["provider_validation"] = provider_validation
    final = normalized["quality"] == "final"
    receipt = {
        "schema": "ax4lab.geometry_receipt.v1", "ok": True, "quality": normalized["quality"],
        "manufacturing_ready": False,  # Geometry alone cannot establish manufacturing readiness.
        "final_geometry_valid": final, "request": normalized, "request_sha256": request_sha256(normalized),
        "engine_version": ENGINE_VERSION, "module_version": record["module_version"],
        "provider_version": record["version"], "source_fingerprint": record["source_fingerprint"],
        "source_files": record["source_files"], "identity": identity,
        "artifacts": {"stl": {"basename": stl.name, "sha256": hashlib.sha256(stl.read_bytes()).hexdigest(),
                              "size_bytes": stl.stat().st_size}},
        "bounds_mm": checked["bounds_mm"], "volume_mm3": checked["volume_mm3"],
        "volume_fraction": checked["volume_mm3"] / math.prod(normalized["specimen_size_mm"]),
        "volume_method": "closed_serialized_triangle_mesh", "checks": checked,
        "provider_metadata": metadata,
    }
    if normalized.get("boundary_cleanup"):
        original = output_dir / "geometry_original.stl"
        receipt["artifacts"]["original_stl"] = {
            "basename": original.name, "sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
            "size_bytes": original.stat().st_size}
    if "section_svg" in record["descriptor"].get("auxiliary_outputs", []):
        from .sections import write_planar_section
        receipt["artifacts"]["section_svg"] = write_planar_section(stl, output_dir / "section.svg")
    with (output_dir / "receipt.json").open("x", encoding="utf-8") as stream:
        stream.write(canonical_json(receipt) + "\n")
    return receipt
