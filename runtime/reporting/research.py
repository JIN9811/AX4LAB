"""Build a portable study from retained owner receipts without a live controller."""

from __future__ import annotations

import argparse
import math
import re
from pathlib import Path

from knowledge.experiment_evidence import measurement_origin
from reporting import reproduce
from reporting.bundle import write_study
from utils import run_outcomes as outcomes

_ANALYSIS = "result.analysis.analysis_artifacts."
_STEPS = ("design", "specimen", "equipment", "analysis")
_TAG = re.compile(r"[\w][\w .()³²°%+-]{0,119}")
_PRIVATE = re.compile(r"password|credential|secret|token|api_key|address|path|url", re.IGNORECASE)


def _tag(value):
    return value if isinstance(value, str) and _TAG.fullmatch(value) else None


def _fields(obj, keys=None):
    """Portable scalar settings only. Keep machine configuration and free text local."""
    if not isinstance(obj, dict):
        return {}
    result = {}
    for k in obj if keys is None else keys:
        v = obj.get(k)
        if not _tag(k) or _PRIVATE.search(k):
            continue
        if (
            _tag(v)
            or type(v) is bool
            or (type(v) in (int, float) and math.isfinite(v))
            or isinstance(v, list)
            and len(v) <= 32
            and all(type(x) in (int, float) and math.isfinite(x) for x in v)
        ):
            result[k] = v
    return result


def _design(spec):
    request = spec.get("geometry_request") or {}
    keys = spec.get("design_space") or {}
    coords = (
        _fields(request.get("parameters"))
        | _fields(spec, keys)
        | _fields(spec.get("requested_parameters"))
        | _fields(spec.get("realized_parameters"))
    )
    if not coords:
        coords = _fields(spec, ("cell_size_mm", "wall_thickness_mm", "orientation_deg"))
    return {
        "geometry": _tag(request.get("geometry_id"))
        or _tag(spec.get("geometry_type"))
        or "unknown",
        "provider": _fields(
            request, ("module_id", "provider_version", "representation", "domain_id")
        ),
        "parameters": coords,
        "requested": _fields(spec.get("requested_parameters")),
        "search_space": _fields(spec.get("design_space")),
        "settings": _fields(
            spec,
            (
                "material",
                "specimen_size_mm",
                "test_type",
                "strain_rate",
                "target_strain",
                "equipment_profile_id",
                "test_protocol_id",
                "printer_profile",
                "temperature_c",
                "layer_height_mm",
                "nozzle_diameter_mm",
                "bed_temperature_c",
                "geometry_role",
            ),
        ),
        "recipe": _fields(
            spec,
            (
                "tpms_resolution",
                "tpms_surface",
                "gyroid_parameterization",
                "tpms_thickness",
                "anisotropy_ratio",
                "orientation_deg",
                "skin_thickness_mm",
                "top_cap_enabled",
                "bottom_cap_enabled",
                "skirt_enabled",
                "defect_ratio",
                "defect_seed",
                "seed",
                "generation_strategy",
                "candidate_id",
                "candidate_fingerprint",
                "source_fingerprint",
            ),
        ),
    }


def _read_trial(run, number, loop, sources, meshes):
    stages = {}
    owners = outcomes.cycle_records(run, loop, number, stages)
    for owner, (manifest, _) in owners.items():
        stages[owner].update(
            _fields(manifest, ("attempt_index", "execution_id", "runtime_mode", "agent_version"))
        )
        stages[owner].update(started=manifest["started_at"], finished=manifest["finished_at"])
    row = {"cycle": number, "stages": stages, "warnings": [], "inputs": {}, "measurement": None}
    try:
        spec = owners["design"][1]["experiment_spec"]
        row["design"] = _design(spec)
        row["specimen_id"] = _tag(spec.get("specimen_id"))
        row["experiment_id"] = _tag(owners["design"][0].get("experiment_id"))
        files = {}
        measurement = outcomes._measurement(run, owners, evidence=files)
        measurement.pop("csv_url")
        manifest, body = owners["analysis"]
        analysis = body["analysis"]
        equipment = owners["equipment"][1]
        obj = analysis["bo_handoff"]["objective"]
        source = analysis["source"]
        origin, _ = measurement_origin(
            spec,
            analysis.get("bo_observation") or {},
            source,
            equipment["equipment_result"],
            equipment["equipment_handoff"],
            run.name,
            number - 1,
        )
        quality = analysis.get("quality_gate") or {}
        row.update(
            origin=origin,
            measurement=measurement,
            geometry=_fields(
                analysis["specimen_geometry"],
                ("gauge_length_mm", "cross_section_area_mm2", "volume_mm3"),
            ),
            objective=_fields(
                obj,
                (
                    "objective_id",
                    "objective_version",
                    "objective_hash",
                    "direction",
                    "score_direction",
                    "uncertainty",
                ),
            ),
            quality=_fields(quality, ("ok_for_metrics", "score", "ok_for_bo")),
            uncertainty=_fields(analysis.get("uncertainty_status"), ("status", "kind", "reason")),
            columns=_fields((source.get("column_mapping") or {}).get("roles")),
            multipliers=_fields(source.get("column_multipliers")),
            encoding=_tag(source.get("encoding")),
            parser=_tag(source.get("parser_id")),
        )
    except outcomes._CORRUPT:
        row["measurement"] = None
        gaps = [k + " " + stages[k]["status"] for k in _STEPS if stages[k]["status"] != "completed"]
        row["excluded"] = ", ".join(gaps) or "measurement evidence inconsistent"
        return row

    # A fabricated mesh takes precedence over the design preview. A reference
    # mesh for an existing part must never be presented as the as-built geometry.
    for owner in ("specimen", "design"):
        try:
            path, sha = outcomes.archived_copy(run, owners[owner][0], "result.stl_path", ".stl")
        except outcomes._CORRUPT:
            continue
        row["mesh"] = {
            "owner": owner,
            "sha256": sha,
            "size_bytes": path.stat().st_size,
            "role": "reference"
            if spec.get("existing_specimen") or spec.get("geometry_role") == "reference_only"
            else owner,
        }
        if meshes:
            files["mesh"] = path, sha
        break
    curve_quality = analysis["utm_metrics"].get("curve_quality")
    warnings = curve_quality.get("warnings") if isinstance(curve_quality, dict) else None
    for name in warnings if isinstance(warnings, list) else ():
        if _tag(name):
            row["warnings"].append(name)
    if row["quality"].get("ok_for_metrics") is False:
        row["excluded"] = "analysis quality gate"
    if measurement["score"] is None:
        row["excluded"] = "objective unavailable"
    if (
        measurement["metric"] in ("peak_force_N", "compressive_strength_MPa")
        and measurement.get("peak_force_limit_reached") is False
    ):
        row["excluded"] = "incomplete peak window"
    if (
        measurement["metric"] == "energy_density_50pct_MJ_per_m3"
        and analysis["utm_metrics"].get("energy_density_limit_reached") is False
    ):
        row["excluded"] = "incomplete strain window"
    try:
        files["canonical"] = outcomes._verified_copy(
            run, manifest, _ANALYSIS + "canonical_curve", ".csv"
        )
    except outcomes._CORRUPT:
        row["warnings"].append("canonical_curve_unavailable")
    for role, (path, digest) in files.items():
        name = f"inputs/{role}/{digest}{path.suffix.lower()}"
        sources[name] = path
        row["inputs"][role] = name
    try:
        outcome = outcomes._optimization(owners)
        bo = owners["bo"][1]["bo_result"]
        row["optimization"] = dict(
            phase=outcome["phase"],
            proposal=outcome["proposal"],
            **_fields(bo, ("backend_active", "strategy", "acquisition")),
            initial_design=_fields(bo.get("initial_design")),
        )
        outcomes._chain(owners, *_STEPS, "knowledge", "bo", "guardian")
        row["guardian"] = _tag(owners["guardian"][1]["guardian"]["decision"])
    except outcomes._CORRUPT:
        pass
    return row


def available_runs(root):
    """Include headless campaigns with owner receipts even if Replay was off."""
    root = Path(root).resolve()
    for run in sorted(root.iterdir(), reverse=True):
        try:
            run = outcomes._child(root, run.name)
            loops = outcomes._child(outcomes._child(run, "runtime"), "loops")
            if loops.is_dir() and any(loops.glob("loop-*/analysis_agent/attempt-*/manifest.json")):
                yield run.name
        except (ValueError, OSError):
            continue


def capture(root, run_id, *, meshes=False):
    root = Path(root).resolve()
    run = outcomes._child(root, run_id)
    loops = outcomes._cycles(run)
    if not loops:
        raise ValueError("No archived cycles")
    preview = outcomes._design_preview(run, loops)
    sources = {}
    trials = [
        _read_trial(run, n, folder, sources, meshes) for n, folder in loops.items() if n != preview
    ]
    return {
        "schema": "ax4lab.study.v1",
        "run_id": run.name,
        "preview_cycle": preview,
        "trials": trials,
    }, sources


def build(root, run_id):
    study, sources = capture(root, run_id)
    return reproduce.analyze(study, sources.__getitem__)


def export(root, run_id, destination, *, meshes=False):
    """Stream the original data once per unique digest. Recheck bytes at copy time."""
    study, sources = capture(root, run_id, meshes=meshes)
    write_study(study, sources, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--meshes", action="store_true", help="Include the available archived STL files"
    )
    parser.add_argument("run", type=Path, help="Archived run directory")
    parser.add_argument("destination", type=Path, help="New report ZIP")
    args = parser.parse_args()
    if args.destination.resolve().is_relative_to(args.run.resolve()):
        parser.error("Choose an output outside the original run")
    with args.destination.open("xb") as target:
        try:
            export(args.run.parent, args.run.name, target, meshes=args.meshes)
        except Exception:
            args.destination.unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    main()
