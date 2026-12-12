"""Read-only loading-work observations for a reviewed, source-specific SEA protocol."""
import csv
import hashlib
import io
import json
import math
import sys
from pathlib import Path

from agents.analysis.loading_curve import curve_through_displacement, integrate_loading_work_mj
from objectives.evaluator import evaluate_objective
from experiments.disconnected_lab.contracts import digest, is_fem_result_route
from experiments.disconnected_lab.provenance import artifact_path, record_bytes
from utils.utm_csv import parse_utm_csv_bytes


METRIC = "specific_energy_absorption_j_per_g"
METHOD = "loading_work_per_source_mass.v1"
REFERENCE = "final_stl_bounds_mm"
MAX_CURVE_ROWS = 16_384


def number(value):
    if type(value) not in (int, float) or not (-sys.float_info.max <= value <= sys.float_info.max):
        raise ValueError("Expected a finite numeric quantity")
    return float(value)


def verify_stl_axis(path, axis, extent, expected_sha):
    """Verify the axis used for strain directly in the Workspace's binary STL."""
    import numpy as np

    with path.open("rb") as stream:
        header = stream.read(84)
        if len(header) != 84:
            raise ValueError("Incomplete final STL header")
        remaining = int.from_bytes(header[80:], "little")
        if not remaining:
            raise ValueError("Empty final STL")
        checksum = hashlib.sha256(header)
        lower, upper = math.inf, -math.inf
        while remaining:
            count = min(remaining, 4096)
            chunk = stream.read(count * 50)
            if len(chunk) != count * 50:
                raise ValueError("Incomplete final STL triangles")
            checksum.update(chunk)
            # Each 50-byte facet has a normal, three float32 XYZ vertices and two attribute bytes.
            coordinates = np.ndarray((count, 3), dtype="<f4", buffer=chunk,
                                     offset=12 + 4 * axis, strides=(50, 12))
            lo, hi = float(coordinates.min()), float(coordinates.max())
            if not math.isfinite(lo) or not math.isfinite(hi):
                raise ValueError("Nonfinite final STL loading reference")
            lower, upper = min(lower, lo), max(upper, hi)
            remaining -= count
        if stream.read(1) or checksum.hexdigest() != expected_sha or (lower, upper) != extent:
            raise ValueError("The archived loading bounds or digest disagree with the final STL")


def loading_protocol(spec):
    protocol = spec.metadata.get("sea_protocol")
    if not isinstance(protocol, dict) or protocol.get("axis") not in ("x", "y", "z"):
        raise ValueError("An explicit SEA loading axis is required")
    axis = protocol["axis"]
    expected = {"method": METHOD, "axis": axis, "strain_interval": [0, 0.5], "geometry_reference": REFERENCE}
    if protocol != expected or [number(x) for x in protocol["strain_interval"]] != [0, 0.5]:
        raise ValueError("The approved SEA protocol must specify zero to 50% loading strain in the final STL frame")
    return expected


def supports_execution_objective(spec):
    return spec.expression == {"op": "metric", "metric_id": METRIC} and spec.direction == "maximize" and not spec.constraints


def reviewed_context(run, plan, compiled, *, check_mesh=False):
    spec = compiled.spec
    if not supports_execution_objective(spec):
        raise ValueError("Expected the registered single-metric SEA objective")
    expected = loading_protocol(spec)
    axis = expected["axis"]
    if "design" not in plan:
        raise ValueError("SEA requires the reviewed final Design and STL")
    raw = record_bytes(run, Path("planning") / plan["specimen_id"] / "experiment_spec.json")
    receipt = json.loads(raw)["geometry_receipt"]
    bounds = receipt["bounds_mm"]
    if not isinstance(bounds, list) or len(bounds) != 2 or any(not isinstance(row, list) or len(row) != 3 for row in bounds):
        raise ValueError("Missing archived final geometry bounds")
    index = ("x", "y", "z").index(axis)
    low, high = (number(row[index]) for row in bounds)
    if check_mesh:
        mesh = artifact_path(run, Path("planning") / plan["specimen_id"] / "specimen.stl")
        verify_stl_axis(mesh, index, (low, high), plan["design"]["stl_sha256"])
    height = high - low
    if not math.isfinite(height) or height <= 0:
        raise ValueError("The approved geometry must have positive initial span on its loading axis")
    return {"objective_hash": compiled.objective_hash, "metric_id": METRIC, **expected,
            "reference_height_mm": height, "interval_mm": [0.0, height * 0.5],
            "stl_sha256": plan["design"]["stl_sha256"], "specification_sha256": hashlib.sha256(raw).hexdigest()}


def source_context(run, state, compiled):
    """Use the same archived geometry identity for execution review and Analysis."""
    from experiments.disconnected_lab.provenance import planning_design
    plan = {'run_id': state.run_id, 'experiment_id': state.experiment_id,
            'specimen_id': state.current_experiment_spec.get('specimen_id'), 'cycle': state.loop_count}
    plan['design'] = planning_design(run, plan)
    return {'design': plan['design'], 'sea': reviewed_context(run, plan, compiled, check_mesh=True)}


def loading_work(points, upper):
    if not 2 <= len(points) <= MAX_CURVE_ROWS or number(upper) <= 0:
        raise ValueError("Invalid SEA loading interval or curve length")
    previous = None
    for point in points:
        x, force = number(point["displacement_mm"]), number(point["force_N"])
        if force < 0 or (previous is None and (x != 0 or force != 0)) or (previous is not None and x <= previous):
            raise ValueError("SEA needs a zero-referenced, monotonic compressive loading branch")
        previous = x
    if previous < upper:
        raise ValueError("The curve does not cover the full approved compression interval")
    clipped, covered = curve_through_displacement(points, upper, endpoint_tolerance_mm=0.0)
    if not covered:
        raise ValueError("Missing measured interval boundary")
    # N mm is mJ. Only the loading branch contributes; dissipation also needs the unloading path.
    return number(integrate_loading_work_mj(clipped) / 1000.0)


def verified_bytes(run, path, checksum):
    raw = record_bytes(run, path)
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError("Evidence changed while reading the reviewed observation")
    return raw


def source_curve(run, ref, source):
    raw = verified_bytes(run, ref["path"], ref["sha256"])
    if max(raw.count(b"\n"), raw.count(b"\r")) > MAX_CURVE_ROWS + 2:
        raise ValueError("Curve exceeds the bounded SEA reader")
    if source == "utm":
        points, probe = parse_utm_csv_bytes(raw)
        if not probe["ok"] or probe["source_format"] != "qmesys_raw":
            raise ValueError("Expected the original QMESYS force/displacement CSV with declared units")
        return points
    try:
        return fem_curve(raw)
    except csv.Error as exc:
        raise ValueError("Malformed FEM curve CSV") from exc


def fem_curve(raw):
    rows = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    if next(rows, []) not in (["displacement_mm", "force_N"], ["displacement_mm", "force_n"]):
        raise ValueError("FEM curve must declare displacement in mm and force in N")
    points = []
    for row in rows:
        if len(row) != 2 or len(points) >= MAX_CURVE_ROWS:
            raise ValueError("Invalid FEM loading curve row")
        points.append({"displacement_mm": float(row[0]), "force_N": float(row[1])})
    return points


def modeled_mass(record, design):
    mass = record["provenance"].get("modeled_mass")
    if (not isinstance(mass, dict) or set(mass) != {"source", "mass_g", "method", "stl_sha256"}
            or mass["source"] != "modeled_design_mass" or mass["stl_sha256"] != design["stl_sha256"]
            or not isinstance(mass["method"], str) or not mass["method"].strip() or number(mass["mass_g"]) <= 0):
        raise ValueError("FEM requires a positive modeled mass in grams for its own STL")
    return {"g": mass["mass_g"], "source": mass["source"], "method": mass["method"]}


def fem_inputs(run, ref, context, design):
    record = json.loads(verified_bytes(run, ref["record"], ref["record_sha256"]))
    provenance = record["provenance"]
    loadcase = record.get("loadcase")
    if not isinstance(loadcase, dict) or set(loadcase) != {"axis", "geometry_reference", "interval_mm"}:
        raise ValueError("FEM loading case requires its native axis, geometry reference and travel interval")
    interval = loadcase["interval_mm"]
    if (provenance.get("sea_context_sha256") != digest(context)
            or ("sea" in provenance and provenance["sea"] != context)
            or loadcase["axis"] != context["axis"] or loadcase["geometry_reference"] != context["geometry_reference"]
            or not isinstance(interval, list) or len(interval) != 2
            or [number(value) for value in interval] != context["interval_mm"]):
        raise ValueError("FEM loading geometry, interval or objective differs from its approved context")
    mass = {**modeled_mass(record, design), "record": ref["record"], "record_sha256": ref["record_sha256"]}
    curve = {"path": record["curve_asset_uri"], "sha256": provenance["artifact_sha256"]["curve_asset_uri"]}
    return mass, curve, provenance["source"]


def evidence_fidelity(metric, source):
    kinds = {"synthetic_qmesys_csv": "synthetic", "synthetic_fem": "synthetic", "recorded_fem": "simulation"}
    if source not in kinds or kinds[source] not in metric.fidelity:
        raise ValueError("Source fidelity is outside the registered metric's supported evidence")
    return kinds[source]


def completed_sources(root, state, compiled, approved_digest, sources, log_path):
    from experiments.disconnected_lab.trace import specimen_evidence

    plan = state["plan"]
    fem_review = bool(plan.get("sea_proposal_sha256") or plan.get("research_branch")) and is_fem_result_route(plan["route"])
    if fem_review and (tuple(sources) != ("fem",) or state["order"] or state["attempts"]):
        raise ValueError("The FEM-only review cannot supply equipment evidence")
    required_status = "ready" if fem_review else "complete"
    if (not compiled or state["approved"] != approved_digest or state["digest"] != approved_digest
            or state["status"] != required_status or state["inflight"] is not None):
        raise ValueError("SEA admission requires a completed, approved route bound to its objective")
    evidence = specimen_evidence(root, plan["run_id"], log_path)
    return {source: observation(root.parent, plan, evidence, source, compiled) for source in sources}


def observation(run, plan, evidence, source, compiled):
    if source not in ("utm", "fem"):
        raise ValueError("Unknown SEA information source")
    context = plan["sea"]
    if (compiled.objective_hash != context["objective_hash"] or evidence["design"] != plan["design"]
            or evidence["run_id"] != plan["run_id"] or evidence["specimen_id"] != plan["specimen_id"]
            or evidence["route_digest"] != digest(plan)):
        raise ValueError("Observation does not belong to the reviewed route, objective and Design")
    if source == "utm":
        record, cas = evidence["utm"], evidence["mass"]
        if (not record or not cas or cas["source"] != "synthetic_cas" or record["mass_receipt"] != cas["receipt"]
                or record.get("sea_context_sha256") != digest(context) or number(cas["kg"]) <= 0):
            raise ValueError("UTM requires its approved loading context and corresponding CAS mass")
        mass = {"source": cas["source"], "g": number(cas["kg"] * 1000), "receipt": cas["receipt"]}
        curve = {"path": record["raw_file"], "sha256": record["raw_sha256"]}
        identifier, raw_source = record["test_id"], record["source"]
        refs = [record["receipt"], cas["receipt"]]
    else:
        fem = evidence["fem"]
        if not fem or plan.get("fem", {}).get("record_sha256") != fem["record_sha256"]:
            raise ValueError("FEM requires a result pinned in the route before approval")
        mass, curve, raw_source = fem_inputs(run, fem, context, plan["design"])
        identifier = fem["sim_id"]
        refs = [fem["record_sha256"]]
    metric = compiled.registry.get(METRIC)
    fidelity = evidence_fidelity(metric, raw_source)
    work = loading_work(source_curve(run, curve, source), context["interval_mm"][1])
    result = evaluate_objective(compiled, {METRIC:work / mass["g"]}, identifier, fidelity=fidelity,
                                provenance_refs=[evidence["route_digest"], context["stl_sha256"], curve["sha256"], *refs])
    return {"run_id": plan["run_id"], "specimen_id": plan["specimen_id"], "design": plan["design"],
            "route_digest": evidence["route_digest"], "sea": context, "information_source": source, "source": raw_source,
            "mass": mass, "curve": curve, "loading_work_j": work, "unit": metric.unit, "evaluation": result.model_dump()}
