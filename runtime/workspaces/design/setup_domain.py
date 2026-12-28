"""Resolve a reviewed search coordinate against one saved Design profile and provider."""
import re

from .profile_reference import FIELDS, profile_reference


SCHEMA = "ax4lab.catalog_domain.v1"


def is_catalog_domain(space):
    return isinstance(space, dict) and space.get("schema") == SCHEMA


def family_hash(request, parameter):
    from .engine import request_sha256
    fixed = {k: v for k, v in request["parameters"].items() if k != parameter}
    return request_sha256({**request, "parameters": fixed})


def _profile_coordinates(pin, memory_root):
    from .agent_inputs import resolve_agent_inputs
    from .catalog import DesignCatalog
    from .engine import active_design_fields
    catalog = DesignCatalog()
    request = resolve_agent_inputs(pin, memory_root=memory_root, catalog=catalog,
                                   require_saved_final=True)["geometry_request"]
    record = catalog.resolve(request["module_id"], request["geometry_id"], request["provider_version"])
    fields = active_design_fields(record["descriptor"], request["representation"], request["parameters"])
    coordinates = {field["key"]: field for field in fields if field["type"] in ("number", "integer")}
    return catalog, request, record, coordinates


def edit_context(message, memory_root):
    """Expose only an explicitly named saved profile to the existing Setup edit prompt."""
    names = re.findall(r"(?<![\w.-])[a-f0-9]{32}(?![\w.-])", message)
    if len(set(names)) != 1:
        return None
    from .profiles import Store
    saved = Store(memory_root / "design_workspace").data["profiles"].get(names[0])
    if not saved:
        return None
    pin = dict(zip(FIELDS, (saved["id"], saved["revision"])))
    from .domains import DomainRegistry
    catalog, request, _, coordinates = _profile_coordinates(pin, memory_root)
    return {**pin, "geometry_id": request["geometry_id"], "schema": SCHEMA,
            "domain_package": DomainRegistry(catalog).reference(request["module_id"]),
            "draft_fields": ["schema", *FIELDS, "parameter", "bounds"],
            "coordinates": [{k: f[k] for k in ("key", "label", "type", "unit", "min", "max") if k in f}
                            for f in coordinates.values()]}


def reviewed_domain(space, memory_root):
    from .engine import canonical_json, normalize_request, request_sha256
    pin = profile_reference(space)
    if not is_catalog_domain(space) or not pin or memory_root is None:
        raise ValueError("Catalog Setup requires an exact saved Design profile and revision")
    catalog, request, record, coordinates = _profile_coordinates(pin, memory_root)
    key = space.get("parameter")
    field = coordinates.get(key) if isinstance(key, str) else None
    if not field:
        raise ValueError("Setup coordinate must be a registered numeric Design parameter")
    bounds = space.get("bounds")
    if (not isinstance(bounds, list) or len(bounds) != 2
            or any(type(v) not in (float, int) or not field["min"] <= v <= field["max"] for v in bounds)
            or bounds[0] >= bounds[1] or field["type"] == "integer" and any(type(v) is not int for v in bounds)):
        raise ValueError("Setup requires two ordered finite bounds in the registered units")
    for value in bounds:
        endpoint = normalize_request({**request, "parameters": {**request["parameters"], key: value}}, catalog)
        if endpoint["parameters"][key] != value:
            raise ValueError("Design provider changed a requested bound")
    domain = {"schema": SCHEMA, **pin, "parameter": key, "bounds": list(bounds),
              "unit": field.get("unit", ""), "module_id": request["module_id"], "geometry_id": request["geometry_id"],
              "provider_version": record["version"], "provider_sha256": record["source_fingerprint"],
              "request_sha256": request_sha256(request), "family_sha256": family_hash(request, key),
              "fixed_parameters": {k: v for k, v in request["parameters"].items() if k != key}}
    # Expanded readback is confirmation material. A caller cannot replace the provider's fixed choices.
    if set(space) - set(domain) or any(canonical_json(space[k]) != canonical_json(domain[k])
                                       for k in space if k not in ("schema", *FIELDS, "parameter", "bounds")):
        raise ValueError("Catalog Setup disagrees with the saved Design profile or provider")
    return domain
