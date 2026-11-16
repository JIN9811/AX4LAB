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


def source_files(record, module):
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
    paths = [RUNTIME_ROOT / name for name in (
        "workspaces/catalog.py", "workspaces/fields.py", "workspaces/design/catalog.py",
        "workspaces/design/engine.py", "workspaces/design/contracts.py", "workspaces/design/dimensions.py", "workspaces/design/meshing.py", "workspaces/design/tool_adapter.py",
        "workspaces/design/sections.py", "mcp_tools/tpms_geometry.py", "mcp_tools/mesh_quality.py", "utils/source_identity.py")]
    paths.extend(sorted((RUNTIME_ROOT / "workspaces/design/providers").glob("*.py")))
    for path in paths:
        if not path.is_file():
            raise ValueError(f"Missing numerical source dependency: {path.name}")
        if not path.resolve().is_relative_to(RUNTIME_ROOT):
            raise ValueError("Numerical source escapes runtime")
        files[path.relative_to(RUNTIME_ROOT).as_posix()] = path
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sorted(files.items())}
    dependencies = {"python": platform.python_version()}
    for name in ("numpy", "scipy", "scikit-image", "trimesh"):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            dependencies[name] = "unavailable"
    hashes.update({"environment/" + name: hashlib.sha256(value.encode()).hexdigest()
                   for name, value in dependencies.items()})
    return dict(sorted(hashes.items()))


def _fingerprint(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class DesignCatalog:
    def __init__(self, root: Path | None = None):
        self.root = Path(root if root is not None else DEFAULT_ROOT).resolve()
        self.modules, self.errors = discover_modules(self.root, _module_schema)
        self.modules.sort(key=lambda m: (m["descriptor"].get("display_order", 100), m["id"]))
        self.geometries = {}
        for module in self.modules:
            geometry_root = module["root"] / "geometries"
            if not geometry_root.resolve().is_relative_to(module["root"]):
                self.errors.append({"module": module["id"], "message": "Geometry directory escapes module"})
                continue
            records, errors = discover_modules(geometry_root, _geometry_schema)
            self.errors.extend({**error, "module_id": module["id"]} for error in errors)
            for record in records:
                try:
                    sources = source_files(record, module)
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
