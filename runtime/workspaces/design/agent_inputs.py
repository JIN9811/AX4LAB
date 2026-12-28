"""Translate ordinary research inputs into the shared, immutable geometry request.

This module reads catalog/profile metadata only. It never submits workspace jobs,
changes profiles, invents BO points, or grants manufacturing/device authority.
"""
from copy import deepcopy

from .catalog import DesignCatalog, parameter_schema
from .engine import normalize_request
from .profiles import Store, review_pending


ALIASES = {
    "lattice_bcc": "bcc", "lattice_fcc": "fcc", "lattice_octet": "octet",
    "octet_lattice": "octet", "honeycomb": "hexagonal_honeycomb",
    "auxetic_reentrant": "reentrant_honeycomb", "random_voronoi": "voronoi",
    "tpms": "gyroid", "tpms_gyroid": "gyroid", "gyroid_tpms": "gyroid",
    "metamaterial": "gyroid", "lattice": "gyroid", "compression_cube": "gyroid",
    "cube": "gyroid", "bending_dominated": "gyroid", "bending_dominated_lattice": "gyroid",
}


def canonical_geometry(value):
    name = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return ALIASES.get(name, name)


def _geometry_name(values):
    name = canonical_geometry(values.get("geometry_type") or values.get("preferred_geometry_type"))
    if name:
        return name
    domain = canonical_geometry(values.get("experiment_domain"))
    # A named geometry can serve as the domain; generic domains are not shapes.
    if domain and any(r["id"] == domain for r in DesignCatalog().geometries.values()):
        return domain
    return ""


def flatten_inputs(source):
    if not isinstance(source, dict):
        raise ValueError("Design inputs must be an object")
    nested = source.get("constraints", {})
    if not isinstance(nested, dict):
        raise ValueError("Design constraints must be an object")
    return {**deepcopy(nested), **{k: deepcopy(v) for k, v in source.items() if k != "constraints"}}


def agent_handoff_error(catalog, record, module_states):
    module_id = record["module_id"]
    module = next(m for m in catalog.modules if m["id"] == module_id)
    if record["descriptor"]["agent_handoff"] is not True:
        return "Design provider is manual-only; agent handoff is not supported"
    if "generate" not in module["descriptor"]["actions"]:
        return "Design agent handoff requires the generate module action"
    if module_states.get(module_id, {"enabled": True}).get("enabled") is not True:
        return "Design geometry module disabled"
    return None


MIN_FINAL_RESOLUTION = 96


def final_request(value):
    if not isinstance(value, dict):
        raise ValueError("geometry_request must be an object")
    result = deepcopy(value)
    # Upgrade a request only. Historical preview evidence never qualifies as a final STL.
    result["quality"] = "final"
    result.setdefault("resolution", 128)
    if type(result["resolution"]) is not int or result["resolution"] < MIN_FINAL_RESOLUTION:
        raise ValueError(f"Agent final geometry resolution must be at least {MIN_FINAL_RESOLUTION}")
    return result


def catalog_input_fields(*, memory_root=None, catalog=None):
    """Expose descriptor-owned inputs, not a second hard-coded geometry list."""
    from .domains import DomainRegistry
    catalog = catalog or DesignCatalog()
    domains = DomainRegistry(catalog)
    saved = Store(memory_root / "design_workspace").data if memory_root is not None else {}
    variants = []
    for record in catalog.geometries.values():
        descriptor = record["descriptor"]
        if agent_handoff_error(catalog, record, saved.get("modules", {})):
            continue
        for mode in descriptor["representations"]:
            fields, defaults = parameter_schema(descriptor, mode)
            variants.append({"module_id": record["module_id"], "geometry_id": record["id"],
                "provider_version": record["version"], "representation": mode,
                "domain_package": domains.reference(record["module_id"]),
                "fields": [{**deepcopy(field), "default": deepcopy(defaults.get(field["key"])),
                            "role": descriptor.get("parameter_roles", {}).get(field["key"], "design")}
                           for field in fields]})
    return {"geometry_type": {"type": "str", "enum": sorted({v["geometry_id"] for v in variants})},
        "geometry_parameters": {"type": "dict", "variants": variants,
            "description": "Only chosen geometry/representation fields; omitted values use disclosed provider defaults."},
        "representation": {"type": "str"}, "geometry_request": {"type": "dict"},
        "design_module_id": {"type": "str"}, "seed": {"type": "int"},
        "design_profile_id": {"type": "str", "profiles": [
            {"id": p["id"], "name": p["name"], "revision": p["revision"]}
            for p in saved.get("profiles", {}).values()]}, "design_profile_revision": {"type": "int"}}


def is_catalog_input(source):
    values = flatten_inputs(source)
    name = _geometry_name(values)
    return bool({"geometry_request", "design_profile_id", "geometry_parameters", "representation",
                 "geometry_candidates", "design_module_id"} & values.keys()) or name not in {"", "gyroid"}


class SamplingReview(ValueError):
    """Public plan feedback derived only from validated numeric geometry fields."""

    def __init__(self, message, geometry, feature, width, required, maximum):
        super().__init__(message)
        self.geometry, self.feature, self.width = geometry, feature, float(width)
        self.required, self.maximum = required, maximum

    def guidance(self, language):
        if language != "ko":
            return f"{self.geometry} · {self}"
        key = {"strut_diameter_mm": "기둥 지름", "wall_thickness_mm": "벽 두께",
               "cell_size_mm": "셀 크기", "wavelength_mm": "파장"}[self.feature]
        base = f"{self.geometry}의 {key} {self.width:g} mm를 구현하려면 해상도 {self.required} 이상이 필요합니다."
        if self.required > self.maximum:
            return f"{base} 이 설계 모듈의 최대 해상도는 {self.maximum}입니다. 시편 크기 또는 {key}를 검토해 주세요."
        return f"{base} 지정한 해상도를 검토해 주세요."


def _planned_geometry(raw, catalog, *, allow_default=False):
    """Change only an omitted sampling default, then reapply the complete provider checks."""
    trial = final_request(raw)
    while True:
        try:
            return normalize_request(trial, catalog)
        except ValueError as exc:
            import math
            import re
            from .engine import MAX_RESOLUTION
            match = re.fullmatch(r"resolution requires (\d+) voxels/samples across (.+)", str(exc))
            if not match or not isinstance(raw, dict):
                raise
            feature = {"diameter": "strut_diameter_mm", "target wall": "wall_thickness_mm",
                       "wall": "wall_thickness_mm", "cell": "cell_size_mm",
                       "wavelength": "wavelength_mm"}.get(match[2])
            width = (raw.get("parameters") or {}).get(feature)
            size = raw.get("specimen_size_mm")
            if not size or not width or not feature:
                raise
            try:
                required = math.ceil(int(match[1]) * max(map(float, size)) / float(width)) + 1
            except (TypeError, ValueError, ArithmeticError):
                raise exc
            if allow_default and trial["resolution"] < required <= MAX_RESOLUTION:
                trial = {**trial, "resolution": required}
                continue
            detail = (f"minimum resolution {required}" if required <= MAX_RESOLUTION else
                      f"required resolution {required} exceeds {MAX_RESOLUTION}")
            raise SamplingReview(f"{exc} ({feature} = {width} mm, {detail}). Review the dimensions or sampling.",
                                 trial.get("geometry_id"), feature, width, required, MAX_RESOLUTION) from exc


def resolve_agent_inputs(source, *, memory_root=None, catalog=None, require_saved_final=False):
    """Return a normalized geometry contract, or None for legacy Gyroid BO.

    Catalog-specific inputs opt Gyroid into the shared final-STL path. Existing
    flat wall/cell requests retain their established BO/generation contract.
    """
    values = flatten_inputs(source)
    name = _geometry_name(values)
    explicit = "geometry_request" in values or "design_profile_id" in values
    if not is_catalog_input(values):
        return None
    catalog = catalog or DesignCatalog()
    saved = Store(memory_root / "design_workspace").data if memory_root is not None else None
    profile_ref = {}
    if "design_profile_id" in values:
        if "geometry_request" in values:
            raise ValueError("Choose geometry_request or design_profile_id, not both")
        profile_id = values["design_profile_id"]
        if not isinstance(profile_id, str) or saved is None or profile_id not in saved["profiles"]:
            raise ValueError("Selected design profile unavailable")
        profile = saved["profiles"][profile_id]
        revision = values.get("design_profile_revision", profile["revision"])
        if type(revision) is not int or revision != profile["revision"]:
            raise ValueError("Selected design profile revision changed")
        if review_pending(profile):
            raise ValueError("Save the reviewed SEA design before selecting it for planning")
        raw = deepcopy(profile["request"])
        if require_saved_final and raw.get("quality") != "final":
            raise ValueError("Save the final design profile before selecting it for Live")
        profile_ref = {"design_profile_id": profile_id, "design_profile_revision": revision}
    elif "geometry_request" in values:
        raw = deepcopy(values["geometry_request"])
    else:
        matches = [r for r in catalog.geometries.values() if r["id"] == name and
                   ("design_module_id" not in values or r["module_id"] == values["design_module_id"])]
        if len(matches) != 1:
            raise ValueError("Unknown or ambiguous design geometry: " + name)
        record = matches[0]
        representation = values.get("representation", record["descriptor"]["default_representation"])
        fields, _ = parameter_schema(record["descriptor"], representation)
        # Legacy controls also reach the provider's explicit migration hook.
        keys = {f["key"] for f in fields} | set(record["descriptor"].get("legacy_parameters", []))
        parameters = {key: deepcopy(values[key]) for key in keys if key in values}
        supplied = values.get("geometry_parameters", {})
        if not isinstance(supplied, dict):
            raise ValueError("geometry_parameters must be an object")
        parameters.update(deepcopy(supplied))
        raw = {"module_id": record["module_id"], "geometry_id": record["id"],
               "provider_version": record["version"], "representation": representation, "parameters": parameters}
        for key in ("specimen_size_mm", "orientation_deg", "seed", "resolution"):
            if key in values:
                raw[key] = deepcopy(values[key])
        if type(raw.get("orientation_deg")) in (int, float):
            raw["orientation_deg"] = [0, 0, raw["orientation_deg"]]
    request = _planned_geometry(raw, catalog, allow_default=isinstance(raw, dict) and
                                "resolution" not in raw and "design_profile_id" not in values)
    if explicit:
        for key, expected in (("geometry_type", request["geometry_id"]),
                              ("specimen_size_mm", request["specimen_size_mm"]),
                              ("representation", request["representation"])):
            if key in values:
                actual = canonical_geometry(values[key]) if key == "geometry_type" else values[key]
                if actual != expected:
                    raise ValueError("Conflicting locked geometry input: " + key)
        if "geometry_parameters" in values:
            supplied = values["geometry_parameters"]
            if not isinstance(supplied, dict):
                raise ValueError("geometry_parameters must be an object")
            merged = {**request, "parameters": {**request["parameters"], **supplied}}
            if normalize_request(merged, catalog) != request:
                raise ValueError("Conflicting locked geometry input: geometry_parameters")
    record = catalog.resolve(request["module_id"], request["geometry_id"], request["provider_version"])
    error = agent_handoff_error(catalog, record, saved["modules"] if saved else {})
    if error:
        raise ValueError(error)
    manufacturing = values.get("manufacturing_constraints", {})
    if not isinstance(manufacturing, dict):
        raise ValueError("manufacturing_constraints must be an object")
    return {"geometry_request": request, "geometry_candidates": deepcopy(values.get("geometry_candidates", [])),
            "manufacturing_constraints": {**values, **deepcopy(manufacturing)}, **profile_ref}
