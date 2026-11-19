"""Translate ordinary research inputs into the shared, immutable geometry request.

This module reads catalog/profile metadata only. It never submits workspace jobs,
changes profiles, invents BO points, or grants manufacturing/device authority.
"""
from copy import deepcopy

from .catalog import DesignCatalog, parameter_schema
from .engine import normalize_request
from .profiles import Store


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


def catalog_input_fields(*, memory_root=None, catalog=None):
    """Expose descriptor-owned inputs, not a second hard-coded geometry list."""
    catalog = catalog or DesignCatalog()
    saved = Store(memory_root / "design_workspace").data if memory_root is not None else {}
    variants = []
    for record in catalog.geometries.values():
        descriptor = record["descriptor"]
        module = next(m for m in catalog.modules if m["id"] == record["module_id"])
        if (not descriptor["agent_handoff"] or "generate" not in module["descriptor"]["actions"] or
                not saved.get("modules", {}).get(record["module_id"], {"enabled": True}).get("enabled")):
            continue
        for mode in descriptor["representations"]:
            fields, defaults = parameter_schema(descriptor, mode)
            variants.append({"module_id": record["module_id"], "geometry_id": record["id"],
                "provider_version": record["version"], "representation": mode,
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


def resolve_agent_inputs(source, *, memory_root=None, catalog=None):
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
        raw = deepcopy(profile["request"])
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
    if not isinstance(raw, dict):
        raise ValueError("geometry_request must be an object")
    raw["quality"] = "final"
    raw.setdefault("resolution", 128)
    if type(raw["resolution"]) is not int or raw["resolution"] < 96:
        raise ValueError("Agent final geometry resolution must be at least 96")
    request = normalize_request(raw, catalog)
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
    module = next(m for m in catalog.modules if m["id"] == request["module_id"])
    if not record["descriptor"]["agent_handoff"] or "generate" not in module["descriptor"]["actions"]:
        raise ValueError("Design provider does not support agent handoff")
    if saved is not None and saved["modules"].get(request["module_id"], {"enabled": True}).get("enabled") is not True:
        raise ValueError("Design geometry module disabled")
    manufacturing = values.get("manufacturing_constraints", {})
    if not isinstance(manufacturing, dict):
        raise ValueError("manufacturing_constraints must be an object")
    return {"geometry_request": request, "geometry_candidates": deepcopy(values.get("geometry_candidates", [])),
            "manufacturing_constraints": {**values, **deepcopy(manufacturing)}, **profile_ref}
