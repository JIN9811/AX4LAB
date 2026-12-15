"""Installed Design capabilities and pinned, code-owned numerical source identity."""
from copy import deepcopy
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import platform

from workspaces.catalog import discover_modules, _safe_reference_url
from workspaces.fields import normalize_fields
from utils.source_identity import attest_module_source

attest_module_source(__file__)


DEFAULT_ROOT = Path(__file__).parent / "modules"
RUNTIME_ROOT = Path(__file__).resolve().parents[2]


def _module_schema(value):
    if value.get("schema") != "ax4lab.design_module.v1":
        raise ValueError("Unsupported design module schema")
    for key, supported in (("actions", {"preview", "generate"}), ("output_kinds", {"stl"})):
        items = value.get(key)
        if (not isinstance(items, list) or not items or
                any(not isinstance(item, str) or item not in supported for item in items) or
                len(items) != len(set(items))):
            raise ValueError(f"Invalid supported {key}")
    if "display_order" in value and (type(value["display_order"]) is not int or not 0 <= value["display_order"] <= 1000):
        raise ValueError("display_order must be an integer in [0, 1000]")
    return value


def _geometry_schema(value):
    if value.get("schema") != "ax4lab.geometry_provider.v1":
        raise ValueError("Unsupported geometry provider schema")
    strategy = value.get('meshing_strategy', 'dense_field')
    if strategy not in ('dense_field', 'planar_extrusion', 'chunked_field'):
        raise ValueError('Unsupported meshing_strategy')
    if strategy != 'dense_field' and value.get('dimension_mode') != 'annular':
        raise ValueError('Bounded meshing strategies require annular providers')
    if strategy == 'planar_extrusion' and value.get('design_dimension') != '2d':
        raise ValueError('Planar extrusion requires a 2d provider')
    if 'sampling_budget_points' in value:
        from .meshing import MAX_GRID_POINTS, MAX_PROVIDER_GRID_POINTS
        budget=value['sampling_budget_points']
        if type(budget) is not int or not MAX_GRID_POINTS <= budget <= MAX_PROVIDER_GRID_POINTS:
            raise ValueError('sampling_budget_points must be within the host allocation limit')
    if type(value.get("agent_handoff", False)) is not bool:
        raise ValueError("agent_handoff must be boolean")
    value = {**value, "agent_handoff": value.get("agent_handoff", False)}
    for key, allowed in (("design_dimension", {"2d", "3d"}), ("dimension_mode", {"annular"})):
        if key in value and (not isinstance(value[key], str) or value[key] not in allowed):
            raise ValueError(f"Invalid {key}")
    if "auxiliary_outputs" in value and value["auxiliary_outputs"] not in ([], ["section_svg"]):
        raise ValueError("Invalid auxiliary_outputs")
    if value.get("auxiliary_outputs") and value.get("design_dimension") != "2d":
        raise ValueError("section_svg requires a planar design")
    modes = value.get("representations")
    if (not isinstance(modes, list) or not modes or
            any(not isinstance(mode, str) or not mode for mode in modes) or len(set(modes)) != len(modes)):
        raise ValueError("Invalid representations")
    if value.get("default_representation") not in modes:
        raise ValueError("Invalid default representation")
    if "representation_labels" in value:
        labels = value["representation_labels"]
        if (not isinstance(labels, dict) or set(labels) - set(modes) or
                any(not isinstance(label, str) or not label.strip() for label in labels.values())):
            raise ValueError("Representation labels must name supported structures")
    if not isinstance(value.get("stochastic", False), bool):
        raise ValueError("stochastic must be boolean")
    if value.get("engine", "field") not in {"field", "legacy_gyroid"}:
        raise ValueError("Unsupported geometry engine")
    normalize_fields(value.get("fields", []), value.get("defaults", {}), {})
    groups = value.get("representation_parameters", {})
    if not isinstance(groups, dict) or set(groups) - set(modes):
        raise ValueError("Invalid representation parameter groups")
    for group in groups.values():
        if not isinstance(group, dict) or set(group) != {"fields", "defaults"}:
            raise ValueError("Representation parameters require fields and defaults")
        normalize_fields(group["fields"], group["defaults"], {})
    keys = {field["key"] for mode in modes for field in parameter_schema(value, mode)[0]}
    if "legacy_parameters" in value:
        legacy = value["legacy_parameters"]
        if (not isinstance(legacy, list) or
                any(not isinstance(key, str) or not key.isidentifier() for key in legacy) or
                len(set(legacy)) != len(legacy) or set(legacy) & keys):
            raise ValueError("legacy_parameters must be unique retired parameter names")
    if "parameter_sections" in value:
        sections = value["parameter_sections"]
        if not isinstance(sections, list) or not sections:
            raise ValueError("parameter_sections must be a non-empty list")
        section_ids, section_fields = [], []
        for section in sections:
            if (not isinstance(section, dict) or set(section) != {"id", "label", "fields"} or
                    any(not isinstance(section[k], str) or not section[k].strip() for k in ("id", "label")) or
                    not isinstance(section["fields"], list) or not section["fields"] or
                    any(not isinstance(key, str) for key in section["fields"])):
                raise ValueError("Invalid parameter section")
            section_ids.append(section["id"])
            section_fields.extend(section["fields"])
        if (len(set(section_ids)) != len(section_ids) or
                len(set(section_fields)) != len(section_fields) or set(section_fields) != keys):
            raise ValueError("parameter_sections must cover each field exactly once")
    if "parameter_roles" in value:
        roles = value["parameter_roles"]
        if (not isinstance(roles, dict) or set(roles) != keys or
                any(not isinstance(role, str) or role not in {"design", "fixed", "numerical"}
                    for role in roles.values())):
            raise ValueError("parameter_roles must cover all representation fields with valid roles")
    for key in ("design_family", "default_basis"):
        if key in value and (not isinstance(value[key], str) or not value[key].strip()):
            raise ValueError(f"{key} must be non-empty text")
    if "design_notes" in value and (not isinstance(value["design_notes"], list) or
            any(not isinstance(note, str) or not note.strip() for note in value["design_notes"])):
        raise ValueError("design_notes must be a list of non-empty text")
    if "research_sources" in value:
        sources = value["research_sources"]
        if (not isinstance(sources, list) or any(
                not isinstance(item, dict) or set(item) != {"title", "url"} or
                not isinstance(item["title"], str) or not item["title"].strip() or
                not _safe_reference_url(item["url"]) for item in sources)):
            raise ValueError("research_sources require a title and valid HTTPS URL")
    if "default_seed" in value and (type(value["default_seed"]) is not int or
                                    not 0 <= value["default_seed"] <= 2**32 - 1):
        raise ValueError("default_seed must be a uint32 integer")
    return value


def parameter_schema(descriptor, representation):
    """A representation group replaces, rather than adds hidden inactive parameters."""
    group = descriptor.get("representation_parameters", {}).get(representation, descriptor)
    return group.get("fields", []), group.get("defaults", {})


def source_files(record, module, *, shared_hashes=None):
    """Dependencies are code-owned, never executable paths supplied in YAML.

    Hash all shared provider implementation files conservatively: changing one
    invalidates all acceptance snapshots. Installed providers must be self-contained
    wrappers over this shared package (no untracked dynamic numerical imports).
    """
    files = {
        "module/module.yaml": module["descriptor_path"],
        "module/provider.py": module["provider_path"],
        "geometry/module.yaml": record["descriptor_path"],
        "geometry/provider.py": record["provider_path"],
    }
    for name, path in files.items():
        owner = module if name.startswith("module/") else record
        if not path.resolve().is_relative_to(owner["root"]):
            raise ValueError("Provider source escapes installed module")
    hashes = _shared_source_hashes() if shared_hashes is None else shared_hashes.copy()
    hashes.update({name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()})
    return dict(sorted(hashes.items()))


def _shared_source_hashes():
    files = {}
    paths = [RUNTIME_ROOT / name for name in (
        "workspaces/catalog.py", "workspaces/fields.py", "workspaces/design/catalog.py",
        "workspaces/design/engine.py", "workspaces/design/contracts.py", "workspaces/design/dimensions.py", "workspaces/design/meshing.py", "workspaces/design/tool_adapter.py",
        "workspaces/design/profile_reference.py", "workspaces/design/sections.py", "workspaces/design/planar_meshing.py", "workspaces/design/planar_wall_guard.py", "workspaces/design/chunked_meshing.py",
        "mcp_tools/tpms_geometry.py", "mcp_tools/mesh_quality.py", "utils/source_identity.py")]
    paths.extend(sorted((RUNTIME_ROOT / "workspaces/design/providers").glob("*.py")))
    for path in paths:
        if not path.is_file():
            raise ValueError(f"Missing numerical source dependency: {path.name}")
        if not path.resolve().is_relative_to(RUNTIME_ROOT):
            raise ValueError("Numerical source escapes runtime")
        files[path.relative_to(RUNTIME_ROOT).as_posix()] = path
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sorted(files.items())}
    dependencies = {"python": platform.python_version()}
    for name in ("numpy", "scipy", "scikit-image", "trimesh", "mapbox-earcut"):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            dependencies[name] = "unavailable"
    hashes.update({"environment/" + name: hashlib.sha256(value.encode()).hexdigest()
                   for name, value in dependencies.items()})
    return hashes


def _fingerprint(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class DesignCatalog:
    def __init__(self, root: Path | None = None):
        self.root = Path(root if root is not None else DEFAULT_ROOT).resolve()
        self.modules, self.errors = discover_modules(self.root, _module_schema)
        self.modules.sort(key=lambda m: (m["descriptor"].get("display_order", 100), m["id"]))
        self.geometries = {}
        # Only this discovery pass shares the numerical environment snapshot.
        # resolve() always rehashes both the provider and its dependencies.
        shared_hashes = None
        for module in self.modules:
            geometry_root = module["root"] / "geometries"
            if not geometry_root.resolve().is_relative_to(module["root"]):
                self.errors.append({"module": module["id"], "message": "Geometry directory escapes module"})
                continue
            records, errors = discover_modules(geometry_root, _geometry_schema)
            self.errors.extend({**error, "module_id": module["id"]} for error in errors)
            for record in records:
                try:
                    if shared_hashes is None:
                        shared_hashes = _shared_source_hashes()
                    sources = source_files(record, module, shared_hashes=shared_hashes)
                    record.update(module_id=module["id"], module_version=module["version"],
                                  source_files=sources, source_fingerprint=_fingerprint(sources))
                    self.geometries[(module["id"], record["id"])] = record
                except (OSError, ValueError) as exc:
                    self.errors.append({"module": record["id"], "message": str(exc)})

    def resolve(self, module_id: str, geometry_id: str, version: str) -> dict:
        if not all(isinstance(value, str) for value in (module_id, geometry_id, version)):
            raise ValueError("Module/provider identity must be strings")
        record = self.geometries.get((module_id, geometry_id))
        if record is None or record["version"] != version:
            raise ValueError("Unknown or unavailable geometry provider/version")
        module = next(item for item in self.modules if item["id"] == module_id)
        try:
            current = source_files(record, module)
        except OSError as exc:
            raise ValueError("Provider source changed or removed; refresh catalog") from exc
        if current != record["source_files"]:
            raise ValueError("Provider source changed; refresh catalog and restart loaded workers")
        return deepcopy(record)
