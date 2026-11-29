"""Review the published Gyroid campaign using its original slicer-normalized measurement."""
import hashlib
import json

from utils.gyroid_contract import BOUNDS

# A revised source is a new review reference; it must never change an existing replay silently.
_DOCUMENT = "gyroid_unit_cell_50pct.json"
_DOCUMENT_SHA256 = "ccbaa75fd3fdd9b597cea3b9aae77b22b17f948c34937865354a2e476f901c4a"
_METHOD = "slicer_mass_loading_work_50pct.v1"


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


def bind_endpoint(endpoint, stages, reference, bound_metrics):
    observation = reference["history"]["historical_observation"]
    metric_id = observation["metric_id"].lower()
    # CAS and slicer mass produce the same dimensional unit, with different evidence contracts.
    if (endpoint["metric"] != metric_id or endpoint["unit"] != observation["unit"]
            or endpoint["stage"] != "analysis" or endpoint["operation"] is not None
            or endpoint.get("method") not in (None, reference["method"])):
        raise ValueError("The historical SEA endpoint requires Analysis, J/g, and the selected slicer method.")
    required = ("design", "specimen", "equipment", "analysis", "bo", "guardian")
    scope = [(step["stage"], step["owner"]) for step in stages if step["stage"] in required]
    if scope != [(stage, f"{stage}_agent") for stage in required]:
        raise ValueError("The historical optimization requires its ordered Design, Specimen, Equipment, Analysis, BO and Guardian owners.")
    if bound_metrics:
        metric = bound_metrics.get(metric_id, {})
        if (len(bound_metrics) != 1 or metric.get("unit") != observation["unit"]
                or (metric.get("protocol") or {}).get("method") != reference["method"]):
            raise ValueError("The active objective is incompatible with the historical measurement protocol.")
    endpoint.update(binding="registered_study_protocol", method=reference["method"],
                    requires=["slicer_plate_mass", "compression_curve"],
                    parameters={"strain_interval": [0, observation["end_fraction_of_initial_height"]],
                                "compression_window_mm": observation["compression_window_mm"],
                                "mass_source": observation["mass_source"], "mass_unit": "g",
                                "coverage": "full_window_required", "normalization": observation["normalization"]})
