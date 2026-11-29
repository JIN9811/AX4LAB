"""Representation-specific public inputs backed by the installed descriptor."""
from copy import deepcopy

from utils.source_identity import attest_module_source
from .catalog import parameter_schema
from .engine import normalize_request, describe_request

attest_module_source(__file__)


def geometry_input_contract(catalog, record, representation=None):
    descriptor = record["descriptor"]
    mode = descriptor["default_representation"] if representation is None else representation
    if not isinstance(mode, str) or mode not in descriptor["representations"]:
        raise ValueError("Unsupported representation")
    template = normalize_request({"module_id": record["module_id"], "geometry_id": record["id"],
        "provider_version": record["version"], "representation": mode,
        "quality": "final", "resolution": 128}, catalog)
    fields, _ = parameter_schema(descriptor, mode)
    field_keys = {field["key"] for field in fields}
    sections = [{**deepcopy(section), "fields": [key for key in section["fields"] if key in field_keys]}
                for section in descriptor.get("parameter_sections", [])]
    return {
        "schema": "ax4lab.geometry_input_contract.v1",
        "module_id": record["module_id"], "module_version": record["module_version"],
        "geometry_id": record["id"], "provider_version": record["version"],
        "representation": mode, "representations": deepcopy(descriptor["representations"]),
        "representation_labels": deepcopy(descriptor.get("representation_labels", {})),
        **{key: deepcopy(descriptor[key]) for key in ("dimension_mode", "design_dimension", "auxiliary_outputs") if key in descriptor},
        "parameters": [{**deepcopy(field), "default": deepcopy(template["parameters"][field["key"]]),
                        "role": descriptor.get("parameter_roles", {}).get(field["key"], "design")}
                       for field in fields],
        "request_template": template,
        "postprocessing": {"boundary_cleanup": {"type":"boolean", "default":False,
            "max_removed_volume_fraction":.001, "original_stl_preserved":True,
            "description":"Remove tiny detached boundary fragments only; retain interior shells and large components."}},
        "design_family": descriptor.get("design_family", ""),
        "design_notes": deepcopy(descriptor.get("design_notes", [])),
        "default_basis": descriptor.get("default_basis", ""),
        "research_sources": deepcopy(descriptor.get("research_sources", [])),
        "parameter_sections": [section for section in sections if section["fields"]],
        **describe_request(template, catalog),
    }
