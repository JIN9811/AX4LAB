"""Shared print-preparation contract. A successful STL is not a physical certificate."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import zipfile

SCHEMA = "ax4lab.printing_requirements.v1"
KEYS = {"schema", "stage", "printable", "support_required", "support_reason", "geometry_sha256",
        "build_orientation_deg", "process_sha256", "process", "support_settings", "checks",
        "evidence_refs", "slice_evidence", "reasons"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def normalize_printing_requirements(value: dict) -> dict:
    if not isinstance(value, dict) or set(value) - KEYS or value.get("schema") != SCHEMA:
        raise ValueError("Invalid printing requirements schema/fields")
    for key in ("printable", "support_required"):
        if key not in value or (value[key] is not None and type(value[key]) is not bool):
            raise ValueError(f"{key} must be boolean or null")
    if value.get("stage") not in {"geometry", "preflight", "sliced", "simulated"}:
        raise ValueError("Invalid print-check stage")
    for key in ("geometry_sha256", "process_sha256"):
        val = value.get(key)
        if key == "process_sha256" and val is None: continue
        if not isinstance(val, str) or not re.fullmatch("[0-9a-f]{64}", val):
            raise ValueError(f"Invalid {key}")
    orientation = value.get("build_orientation_deg")
    if (not isinstance(orientation, list) or len(orientation) != 3 or
            any(type(x) not in (int,float) or not math.isfinite(x) for x in orientation)):
        raise ValueError("Invalid build orientation")
    for key in ("support_reason", "reasons", "evidence_refs"):
        if not isinstance(value.get(key), list) or any(not isinstance(x, str) for x in value[key]):
            raise ValueError(f"Invalid {key}")
    for key in ("process", "support_settings", "checks"):
        if not isinstance(value.get(key), dict): raise ValueError(f"Invalid {key}")
    if value["printable"] is True and (value["stage"] != "sliced" or not value.get("slice_evidence")
            or value["support_required"] is None or value["reasons"]):
        raise ValueError("Final printability requires real slice evidence")
    # Validate JSON finiteness before persistence or cross-worker transport.
    digest(value)
    return deepcopy(value)


def initial_requirements(stl_path):
    return dict(schema=SCHEMA, stage="geometry", printable=None, support_required=None,
        support_reason=[], geometry_sha256=file_digest(stl_path), build_orientation_deg=[0.,0.,0.],
        process_sha256=None, process={}, support_settings={}, checks={}, evidence_refs=[], reasons=[])


def bind_requirements(payload):
    """Normalize once at the existing printer API; preserve omitted legacy requests."""
    result = deepcopy(payload)
    spec = result.get("experiment_spec") or {}
    top, nested = result.get("printing_requirements"), spec.get("printing_requirements")
    if top is None and nested is None: return result
    if top is not None and nested is not None and top != nested:
        raise ValueError("Conflicting printing requirements")
    requirements = normalize_printing_requirements(top if top is not None else nested)
    artifact_keys = {'bambu_artifact_path', 'sliced_artifact_path', 'artifact_path', 'gcode_path',
                     'gcode_3mf_path', 'artifact_url', 'bambu_artifact_url', 'project_file_url'}
    if any(source.get(key) for source in (result, result.get('print') or {}) for key in artifact_keys):
        raise ValueError('New print checks require local slicing, not a pre-sliced artifact')
    if file_digest(result.get("stl_path", "")) != requirements["geometry_sha256"]:
        raise ValueError("Printing geometry hash changed")
    if requirements["build_orientation_deg"] != [0,0,0]:
        raise ValueError("Apply orientation to the STL and reassess before slicing")
    if requirements["printable"] is False:
        raise ValueError("Geometry/process print check failed")
    result["printing_requirements"] = requirements
    result["experiment_spec"] = {**spec, "printing_requirements": requirements}
    return result


def support_enabled(requirements):
    value = normalize_printing_requirements(requirements)["support_required"]
    if value is None: raise ValueError("Support requirement is unassessed")
    return value


def check_support_override(spec, required):
    """Explicit conflicting support controls are errors, not silently ignored."""
    for source in (spec, spec.get("print", {})):
        for key in ("enable_support", "support_material"):
            if key in source:
                value = source[key]
                enabled = value is True or value in ("1", "true", 1)
                if required and not enabled: raise ValueError("Required support conflicts with explicit disable")


def _gcode_text(path):
    path = Path(path)
    if path.suffix == ".3mf":
        with zipfile.ZipFile(path) as archive:
            files = [i for i in archive.infolist() if i.filename.lower().endswith(".gcode")]
            if len(files) != 1 or files[0].file_size > 128*1024*1024:
                raise ValueError("Print check requires one bounded G-code plate")
            return archive.read(files[0]).decode("utf-8", errors="replace")
    if path.stat().st_size > 128*1024*1024: raise ValueError("G-code exceeds print-check budget")
    return path.read_text(encoding="utf-8", errors="replace")


def finalize_print_check(requirements, stl_path, artifact_path, resolved_settings, *, simulated=False):
    result = normalize_printing_requirements(requirements)
    if file_digest(stl_path) != result["geometry_sha256"]:
        raise ValueError("Sliced geometry differs from assessed geometry")
    if simulated:
        result.update(stage="simulated", printable=None)
        return result
    text = _gcode_text(artifact_path)
    reasons = list(result["reasons"])
    # Comments alone (including virtual fixtures) cannot establish toolpath evidence.
    number = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
    extrusion = bool(re.search(r"(?m)^G[123]\s[^;\n]*\b[XY]" + number + r"[^;\n]*\bE" + number, text))
    generator = re.search(r"(?im)^;.*(?:generated by|BambuStudio|PrusaSlicer)[^\n]*", text)
    support = bool(re.search(r"(?im)^;\s*(?:TYPE|FEATURE):\s*Support", text))
    if not extrusion or not generator or "VIRTUAL PRUSASLICER OUTPUT" in text:
        reasons.append("real_extrusion_toolpath_unverified")
    if result["support_required"] is True and not support:
        reasons.append("required_support_toolpath_missing")
    if result["support_required"] is None:
        reasons.append("support_unassessed")
    unknown_removal = result["support_required"] is True and result["process"].get("support_removal_verified") is not True
    if unknown_removal: reasons.append("support_removal_unassessed")
    result.update(stage="sliced", process_sha256=digest(resolved_settings),
        printable=(None if unknown_removal and all(r == "support_removal_unassessed" for r in reasons)
                   else not reasons), reasons=list(dict.fromkeys(reasons)),
        slice_evidence={"artifact_sha256":file_digest(artifact_path),
                        "settings_sha256":digest(resolved_settings),
                        "generator":generator.group(0).strip("; ") if generator else None,
                        "extrusion_toolpath":extrusion, "support_toolpath":support, "simulated":False})
    return normalize_printing_requirements(result)
