"""Review the published Gyroid campaign using its original slicer-normalized measurement."""
import hashlib
import json
from pathlib import Path
import re

from utils.gyroid_contract import BOUNDS

# A revised source is a new review reference; it must never change an existing replay silently.
_DOCUMENT = "gyroid_unit_cell_50pct.json"
_DOCUMENT_SHA256 = "ccbaa75fd3fdd9b597cea3b9aae77b22b17f948c34937865354a2e476f901c4a"
_METHOD = "slicer_mass_loading_work_50pct.v1"
_PUBLIC_SUMMARY = "system/runtime/evidence/2026-09-28-campaign-archive-summary.json"


def references(runtime_root):
    try:
        with (runtime_root / "app" / _DOCUMENT).open("rb") as source:
            raw = source.read(8193)
    except OSError:
        return {}
    if len(raw) > 8192 or hashlib.sha256(raw).hexdigest() != _DOCUMENT_SHA256:
        return {}
    data = json.loads(raw)
    study_id = data["history"]["evidence_id"]
    return {study_id: {**data, "study_id": study_id, "sha256": _DOCUMENT_SHA256, "method": _METHOD}}


def search_aliases(reference):
    if reference.get("sha256") != _DOCUMENT_SHA256:
        return ()
    return ("unit cell", "unit-cell", "유닛셀", "유닛 셀", "자이로이드")


def trial_history(runtime_root, reference):
    """Project published audit counts without opening any archived run or disclosing its results."""
    if reference.get("sha256") != _DOCUMENT_SHA256:
        return None
    history = reference.get("history")
    sources = history.get("sources") if isinstance(history, dict) else None
    if not isinstance(sources, list):
        return {"status": "unavailable"}
    hashes = [row.get("sha256") for row in sources if isinstance(row, dict) and row.get("path") == _PUBLIC_SUMMARY]
    if len(hashes) != 1 or not isinstance(hashes[0], str) or not re.fullmatch(r"[0-9a-f]{64}", hashes[0]):
        return {"status": "unavailable"}
    expected = hashes[0]
    path = runtime_root.resolve().parent / _PUBLIC_SUMMARY
    unavailable = {"status": "unavailable", "source_sha256": expected}
    try:
        if path.resolve() != path:
            return unavailable
        with path.open("rb") as source:
            raw = source.read(65537)
    except OSError:
        return unavailable
    if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != expected:
        return unavailable
    audit = json.loads(raw)
    trials = audit["iterations"]
    phase_counts = {}
    for trial in trials:
        counts = phase_counts.setdefault(trial["bo_phase"], {"count": 0, "next_candidate_present": 0})
        counts["count"] += 1
        counts["next_candidate_present"] += int(trial["next_candidate_present"])
    # Next-candidate presence belongs to a proposal for a later trial, not a second measurement of this specimen.
    last = max(trials, key=lambda trial: trial["iteration"])
    checks = audit["verification"]
    return {"status": "verified", "scope": "historical_observations_only", "source_sha256": expected,
            "completed_observations": len(trials), "observations_by_phase": phase_counts,
            "last_observation": {"iteration": last["iteration"], "phase": last["bo_phase"],
                                 "next_candidate_present": last["next_candidate_present"]},
            **{name: checks[name] for name in ("identity_matches", "design_fabrication_stl_hash_matches",
                                               "curve_and_metric_hash_matches", "sea_formula_matches",
                                               "physical_fabrication_independently_audited")}}


def validate_setup(reference, values):
    history = reference["history"]
    observation = history["historical_observation"]
    expected = {
        "geometry_type": "gyroid", "geometry_id": "gyroid", "preferred_geometry_type": "gyroid",
        "specimen_size_mm": history["specimen_dimensions_mm"], "gauge_length_mm": history["specimen_dimensions_mm"][2],
        "compression_window_mm": observation["compression_window_mm"], "mass_source": observation["mass_source"],
        "objective_direction": "maximize", "relative_density": history["relative_density"],
        **{key: history["parameter_bounds_mm"][variable] for key, variable in BOUNDS.items()},
    }
    for scope in (values, values.get("geometry_request") or {}):
        if not isinstance(scope, dict):
            raise ValueError("The current geometry request cannot be verified against the reference.")
        for key, value in expected.items():
            stored = scope.get(key)
            if stored is None or stored == "":
                continue
            if isinstance(stored, str):
                stored = stored.casefold()
            if stored != value:
                raise ValueError(f"The saved study conflicts with {key}; review a different experiment.")
        if scope.get("objective_type") and str(scope["objective_type"]).casefold() not in (
                "sea", "specific energy absorption", observation["metric_id"].casefold()):
            raise ValueError("The saved study differs from the current objective.")
        if scope.get("design_profile_id"):
            raise ValueError("The saved Gyroid study does not bind a Design Workspace profile revision.")


def selected_reference(context, study_id, graph, runtime_root, setup):
    reference = context.get("study_references", {}).get(study_id)
    if reference is None:
        raise ValueError("The selected study reference is unavailable or has changed.")
    template = reference["replay_choice"]["source_graph"]
    if (graph.id, graph.version) != (template["id"], template["version"]):
        raise ValueError("The selected study requires its original closed-loop graph.")
    path = runtime_root / "graphs" / "configs" / f"{graph.id}.yaml"
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != template["sha256"]:
            raise ValueError("The installed source graph has changed since the study was registered.")
    validate_setup(reference, setup)
    return reference


def _review_measurement_sources(stages, scope):
    # These are the data contracts used by Specimen/Analysis for slicer mass and the UTM file.
    contracts = {
        "design": ("design_candidate", (), ("experiment_spec",)),
        "specimen": ("specimen_fabrication", ("experiment_spec",), ("specimen_result",)),
        "equipment": ("utm_compression_cycle", (), ("utm_csv_path",)),
        "analysis": ("utm_measurement_analysis", ("experiment_spec", "utm_csv_path"), ()),
    }
    positions = []
    for name, (operation, reads, writes) in contracts.items():
        selected = [(i, step) for i, step in enumerate(stages) if step["stage"] == name]
        cap = scope["capabilities"].get(name, {})
        if (len(selected) != 1 or selected[0][1]["owner"] != f"{name}_agent"
                or selected[0][1].get("operation") not in (None, operation)
                or operation not in cap.get("operations", ())
                or not set(reads).issubset(cap.get("evidence_inputs", ()))
                or not set(writes).issubset(cap.get("evidence_outputs", ()))):
            raise ValueError(f"The study method needs a uniquely identified {name} stage with its {operation} evidence contract.")
        positions.append(selected[0][0])
    if positions != sorted(positions):
        raise ValueError("The proposed trial must design and fabricate its specimen, acquire its compression curve, then analyze it.")
    same_trial = {(h["producer"], h["artifact"], h["consumer"]) for h in scope["handoffs"] if h["use"] == "same_trial"}
    if (("design", "experiment_spec", "specimen") not in same_trial
            or ("equipment", "utm_csv_path", "analysis") not in same_trial
            or not any(p == "specimen" and artifact == "specimen_result" for p, artifact, _ in same_trial)):
        raise ValueError("Bind the design, sliced specimen result and UTM curve to the same trial before reviewing this method.")


def bind_endpoint(endpoint, stages, reference, bound_metrics, *, study_scope=None):
    observation = reference["history"]["historical_observation"]
    metric_id = observation["metric_id"].lower()
    if (endpoint["metric"] != metric_id or endpoint["unit"] != observation["unit"]
            or endpoint["stage"] != "analysis" or endpoint.get("operation") is not None
            or endpoint.get("method") not in (None, reference["method"])):
        raise ValueError("The historical SEA endpoint requires Analysis, J/g, and the selected slicer method.")
    parameters = {"strain_interval": [0, observation["end_fraction_of_initial_height"]],
                  "compression_window_mm": observation["compression_window_mm"],
                  "mass_source": observation["mass_source"], "mass_unit": "g", "coverage": "full_window_required",
                  "normalization": observation["normalization"]}
    metric = bound_metrics.get(metric_id, {})
    bound_protocol = metric.get("protocol") or {}
    if bound_metrics and (len(bound_metrics) != 1 or metric.get("unit") != observation["unit"]
                          or not isinstance(bound_protocol, dict) or bound_protocol.get("method") != reference["method"]):
        raise ValueError("The active objective is incompatible with the historical measurement protocol.")
    if study_scope is None:
        required = ("design", "specimen", "equipment", "analysis", "bo", "guardian")
        scope = [(step["stage"], step["owner"]) for step in stages if step["stage"] in required]
        if scope != [(stage, f"{stage}_agent") for stage in required]:
            raise ValueError("The historical optimization requires its ordered Design, Specimen, Equipment, Analysis, BO and Guardian owners.")
        binding = "registered_study_protocol"
    else:
        registered = references(Path(__file__).resolve().parents[1]).get(reference.get("study_id"))
        if reference != registered or endpoint.get("method") != reference["method"]:
            raise ValueError("The authored method and exact registered study evidence must agree.")
        setup = study_scope["setup"]
        validate_setup(reference, setup)
        for source in (setup, setup.get("geometry_request") or {}, bound_protocol):
            for key, expected in parameters.items():
                if key in source and source[key] != expected:
                    raise ValueError(f"The proposed {key} conflicts with the registered study measurement.")
        _review_measurement_sources(stages, study_scope)
        binding = "registered_study_measurement"
        # The cited campaign does not identify its material. Formula compatibility is distinct from material comparability.
        endpoint.update(evidence_status="planned", reference_material="not_reported",
                        study_id=reference["study_id"], study_sha256=reference["sha256"])
    endpoint.update(binding=binding, method=reference["method"], requires=["slicer_plate_mass", "compression_curve"],
                    parameters=parameters)
