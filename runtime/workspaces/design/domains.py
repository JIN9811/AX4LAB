"""Read-only domain metadata for installed Design modules and their geometry providers.

A package describes the current catalog. Request validation, Setup approvals, device
availability and evidence remain with their existing owners.
"""

from copy import deepcopy
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from objectives.metric_registry import MetricRegistry
from utils.printing_requirements import SCHEMA as PRINT_SCHEMA
from utils.yaml_cache import read_yaml
from workspaces.catalog import _contained_file, _identity, _safe_metadata

from .catalog import DesignCatalog, parameter_schema
from .engine import active_design_fields, request_sha256

SCHEMA = "ax4lab.domain_package.v1"
_AXIS = Literal["x", "y", "z"]
_PLANNED_SOLVERS = {
    "voxel_elastic": {"label": "Voxel elasticity", "scope": "elastic_only"},
    "virtual_compression": {
        "label": "Virtual compression (uncalibrated surrogate)",
        "scope": "full_range",
    },
}


class _Metadata(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, str_min_length=1
    )


class _Manufacturing(_Metadata):
    process: str
    inputs: list[str]


class _Analysis(_Metadata):
    method: str
    reference: str


class _Simulation(_Metadata):
    loading_axis: _AXIS
    planned_solvers: list[str]


class _Knowledge(_Metadata):
    tags: list[str]
    reference: str


class _Presentation(_Metadata):
    specimen_label: str
    loading_label: str


class _Manifest(_Metadata):
    schema_id: Literal[SCHEMA] = Field(alias="schema")
    id: str
    version: str
    label: str
    axes: dict[_AXIS, str] = Field(min_length=3)
    manufacturing: _Manufacturing
    analysis: _Analysis
    simulation: _Simulation
    objectives: list[str]
    knowledge: _Knowledge
    presentation: _Presentation


def _read_package(module, catalog, metrics):
    path = _contained_file(module["root"], Path("domain.yaml"), "domain package")
    raw = read_yaml(path)
    _safe_metadata(raw)
    manifest = _Manifest.model_validate(raw)
    package = manifest.model_dump(by_alias=True)
    _identity(package)
    for values in (
        manifest.simulation.planned_solvers,
        manifest.objectives,
        manifest.manufacturing.inputs,
        manifest.knowledge.tags,
    ):
        if len(values) != len(set(values)):
            raise ValueError("Duplicate domain package entry")
    package["module_id"] = module["id"]
    package["module_version"] = module["version"]
    package["geometry_providers"] = [
        {
            "geometry_id": record["id"],
            "provider_version": record["version"],
            "label": record["descriptor"]["label"],
            "representations": list(record["descriptor"]["representations"]),
            "source_fingerprint": record["source_fingerprint"],
        }
        for (owner, _), record in catalog.geometries.items()
        if owner == module["id"]
    ]
    package["manufacturing"]["requirements_schema"] = PRINT_SCHEMA
    package["units"] = {
        "length": "mm",
        "angle": "deg",
        "displacement": "mm",
        "force": "N",
        "mass": "g",
    }
    package["simulation"]["solvers"] = []
    package["simulation"]["planned_solvers"] = [
        {"id": key, **_PLANNED_SOLVERS[key], "status": "planned", "supported": False}
        for key in manifest.simulation.planned_solvers
    ]
    package["objectives"] = [
        {"metric_id": metric.metric_id, "label": metric.label, "unit": metric.unit}
        for metric in map(metrics.get, manifest.objectives)
    ]
    package["package_sha256"] = request_sha256(package)
    return package


class DomainRegistry:
    """Discover optional sidecars alongside one catalog snapshot, without loading providers."""

    def __init__(self, catalog=None):
        self.catalog = catalog or DesignCatalog()
        self._packages = {}
        self.errors = []
        metrics = MetricRegistry.default()
        owners = {}
        for module in self.catalog.modules:
            sidecar = module["root"] / "domain.yaml"
            try:
                if not sidecar.exists() and not sidecar.is_symlink():
                    continue
                package = _read_package(module, self.catalog, metrics)
            except (KeyError, OSError, RuntimeError, ValueError, yaml.YAMLError):
                # Preserve legacy Design access and keep local filenames out of API diagnostics.
                self.errors.append({"module": module["id"], "message": "Invalid domain package"})
                continue
            owners.setdefault(package["id"], []).append(module["id"])
            self._packages[module["id"]] = package
        for modules in owners.values():
            if len(modules) > 1:
                for module_id in modules:
                    self._packages.pop(module_id)
                    self.errors.append(
                        {"module": module_id, "message": "Duplicate domain package ID"}
                    )

    def packages(self):
        return deepcopy(list(self._packages.values()))

    def package(self, module_id):
        return deepcopy(self._packages.get(module_id, {}))

    def reference(self, module_id):
        package = self._packages.get(module_id)
        if not package:
            return {}
        return {k: package[k] for k in ("id", "version", "label", "module_id", "package_sha256")}

    def for_spec(self, spec):
        """Project one registered representation. A legacy flat name must be unambiguous."""
        if not isinstance(spec, dict):
            return {}
        request = spec.get("geometry_request", spec)
        if not isinstance(request, dict):
            return {}
        module = request.get("module_id", request.get("design_module_id"))
        geometry = request.get("geometry_id", request.get("geometry_type"))
        matches = [
            r
            for (m, g), r in self.catalog.geometries.items()
            if g == geometry and (module is None or m == module)
        ]
        if len(matches) != 1:
            return {}
        record = matches[0]
        package = self._packages.get(record["module_id"])
        if not package or request.get("provider_version", record["version"]) != record["version"]:
            return {}
        descriptor = record["descriptor"]
        mode = request.get("representation", descriptor["default_representation"])
        if mode not in descriptor["representations"]:
            return {}
        _, defaults = parameter_schema(descriptor, mode)
        parameters = request.get("parameters", request.get("geometry_parameters", request))
        if not isinstance(parameters, dict):
            return {}
        fields = active_design_fields(descriptor, mode, {**defaults, **parameters})
        result = deepcopy({k: v for k, v in package.items() if k != "geometry_providers"})
        result.update(
            geometry_id=record["id"],
            geometry_label=descriptor["label"],
            provider_version=record["version"],
            source_fingerprint=record["source_fingerprint"],
            representation=mode,
            representation_label=descriptor.get("representation_labels", {}).get(mode, mode),
            variables=[{**deepcopy(field), "unit": field.get("unit", "")} for field in fields],
        )
        result["knowledge"].update(
            design_family=descriptor.get("design_family", ""),
            design_notes=deepcopy(descriptor.get("design_notes", [])),
            research_sources=deepcopy(descriptor.get("research_sources", [])),
        )
        return result


def domain_for_spec(spec, *, catalog=None):
    """Look up a geometry request, experiment specification or legacy flat campaign."""
    return DomainRegistry(catalog).for_spec(spec)
