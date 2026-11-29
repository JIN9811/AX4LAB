"""Family-independent, conservative mesh/process preflight (not FEA or print proof)."""
from pathlib import Path
import math
from utils.printing_requirements import initial_requirements, digest

PROCESS_KEYS = {"nozzle_diameter_mm", "layer_height_mm", "minimum_feature_size_mm",
    "build_volume_mm", "material", "max_unsupported_overhang_deg", "support_removal_verified"}


def assess_mesh_printability(stl_path: Path, process: dict) -> dict:
    from utils.compute_pool import compute_enabled, compute_sync
    if compute_enabled():
        return compute_sync("geometry.printability", {"stl_path":str(stl_path), "process":process})
    import numpy as np
    import trimesh
    from mcp_tools.mesh_quality import PRINTABILITY_FACE_LIMIT, inspect_stl
    from mcp_tools.wall_thickness import inspect_wall_thickness
    path = Path(stl_path)
    if path.stat().st_size > 256*1024*1024: raise ValueError("STL exceeds print-check budget")
    result = initial_requirements(path)
    resolved = {k:v for k,v in process.items() if k in PROCESS_KEYS}
    result.update(stage="preflight", process=resolved, process_sha256=digest(resolved))
    quality = inspect_stl(path)
    result["checks"]["mesh"] = {k:quality.get(k) for k in ("ok", "watertight", "disconnected_components", "reject_reasons")}
    if not quality["ok"]:
        result.update(printable=False, reasons=["mesh_checks_failed"])
        return result
    numbers = ("nozzle_diameter_mm", "layer_height_mm", "minimum_feature_size_mm", "max_unsupported_overhang_deg")
    volume = resolved.get("build_volume_mm")
    if (any(type(resolved.get(k)) not in (int,float) or not math.isfinite(resolved[k]) or resolved[k] <= 0 for k in numbers)
            or not isinstance(volume, list) or len(volume) != 3 or
            any(type(v) not in (float,int) or not math.isfinite(v) or v <= 0 for v in volume)
            or not isinstance(resolved.get("material"), str) or not resolved["material"].strip()):
        result["reasons"] = ["process_incomplete"]
        return result
    mesh = trimesh.load_mesh(path, process=True)
    if len(mesh.faces) > PRINTABILITY_FACE_LIMIT: raise ValueError("Mesh face budget exceeded")
    reasons = result["reasons"]
    if np.any(mesh.extents > np.asarray(volume)+1e-5): reasons.append("outside_build_volume")
    if resolved["layer_height_mm"] > .75*resolved["nozzle_diameter_mm"]: reasons.append("layer_exceeds_nozzle_rule")
    angle = resolved["max_unsupported_overhang_deg"]
    if not 0 < angle <= 60: reasons.append("unsupported_overhang_limit")
    wall = inspect_wall_thickness(path, max(resolved["minimum_feature_size_mm"], resolved["nozzle_diameter_mm"]))
    if wall.get("reason") == "no_interior_sheet_faces":
        # Boxes have only crop faces; measure them rather than guessing a nominal wall.
        wall = inspect_wall_thickness(path, max(resolved["minimum_feature_size_mm"], resolved["nozzle_diameter_mm"]), exclude_crop=False)
    result["checks"]["wall"] = wall
    if wall["status"] != "pass": reasons.append("minimum_feature_" + wall["status"])
    tri = mesh.triangles
    bed = (tri[:,:,2].max(axis=1) <= mesh.bounds[0,2] + 1e-4) & (mesh.face_normals[:,2] < -.99)
    contact = float(np.sum(mesh.area_faces[bed]))
    result["checks"]["bed_contact_area_mm2"] = contact
    if contact <= 1e-6: reasons.append("no_planar_bed_contact")
    overhang = (mesh.face_normals[:,2] < -math.sin(math.radians(angle))) & ~bed
    area = float(np.sum(mesh.area_faces[overhang]))
    required = area > max(1e-6, resolved["nozzle_diameter_mm"]**2)
    result["support_required"] = required
    result["support_reason"] = ["downward_faces_exceed_process_angle"] if required else []
    result["checks"].update(unsupported_face_area_mm2=area,
        support_method="conservative_downward_faces_excluding_bed; no unsupported bridge exemptions",
        build_orientation="exported_STL_axes; translation_to_bed_only")
    result["support_settings"] = {"enabled":required, "build_plate_only":False}
    result["printable"] = False if reasons else None
    return result


def process_from_payload(payload):
    spec = payload.get("experiment_spec") or {}
    values = {**(payload.get("constraints") or {}), **spec}
    return dict(nozzle_diameter_mm=values.get("nozzle_diameter_mm"),
        layer_height_mm=values.get("layer_height_mm"),
        minimum_feature_size_mm=max(float(values.get(k, .4)) for k in
            ("minimum_feature_size_mm", "min_wall_thickness_mm", "fdm_min_wall_thickness_mm")),
        build_volume_mm=values.get("max_specimen_size_mm", values.get("specimen_size_mm")),
        material=payload.get("material", spec.get("material")),
        max_unsupported_overhang_deg=values.get("fdm_max_unsupported_overhang_deg", 45),
        support_removal_verified=values.get("support_removal_verified"))


def manufacturing_report(payload, legacy=None):
    requirements = assess_mesh_printability(payload["stl_path"], process_from_payload(payload))
    reasons = list((legacy or {}).get("reject_reasons", []))
    if requirements["printable"] is False: reasons.extend(requirements["reasons"])
    pending = requirements["reasons"] == ["process_incomplete"]
    status = "fail" if reasons else ("review_required" if pending else "pass")
    return {**(legacy or {}), "ok":status == "pass", "tool":"geometry.check_manufacturability",
        "manufacturability_status":status, "manufacturability_phase":"mesh_process_preflight",
        "reject_reasons":reasons or (["process_incomplete"] if pending else []),
        "printing_requirements":requirements, "expected_mass_g":None, "expected_print_time_min":None,
        "wall_thickness_verification":requirements["checks"].get("wall", {}),
        "bed_contact_area_mm2":requirements["checks"].get("bed_contact_area_mm2"),
        "overhang_risk":"support_required" if requirements["support_required"] else "unassessed",
        "unsupported_island_risk":"slice_pending", "warnings":["Final print check pending local slicing."]}
