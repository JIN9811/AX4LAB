"""Bind an experiment to its Design revision, measurement receipt and objective."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re

from objectives.metric_registry import DEFAULT_METRICS

_LOG = logging.getLogger(__name__)
_METRICS = {m.metric_id: m for m in DEFAULT_METRICS}
_CONDITIONS = (
    "material",
    "nozzle_diameter_mm",
    "layer_height_mm",
    "printer_profile",
    "equipment_profile_id",
    "target_strain",
    "strain_rate",
    "gauge_length_mm",
    "cross_section_area_mm2",
    "orientation_deg",
    "test_protocol_id",
)
_SAFE_TAG = re.compile(r"[a-zA-Z0-9_./:-]{1,90}")


def _map(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _serialize(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def series_key(value):
    return hashlib.sha256(_serialize(value).encode()).hexdigest()


def _digest(value):
    return value.lower() if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) else ""


def _raw_hash(record):
    refs = _map(record.get("artifact_refs")).get("analysis_artifacts") or []
    hashes = _map(_map(record.get("provenance")).get("artifact_fingerprints"))
    return next(
        (
            _digest(hashes.get(ref.get("path")))
            for ref in refs
            if isinstance(ref, dict) and ref.get("kind") == "utm_csv" and _digest(hashes.get(ref.get("path")))
        ),
        "",
    )


def _legacy_virtual(spec):
    return _map(spec.get("test_mode_profile")).get("profile_id") == "virtual_bridge"


def _coordinate_values(spec, contract):
    req = _map(spec.get("geometry_request"))
    nested = _map(req.get("parameters"))
    axis = _map(contract.get("catalog_domain")).get("parameter")
    requested = _map(spec.get("requested_parameters"))
    keys = (
        [axis]
        if axis
        else contract.get("parameter_space")
        or spec.get("design_space")
        or requested
        or nested
        or spec.get("realized_parameters")
        or {}
    )
    values = {**requested, **_map(spec.get("realized_parameters")), **spec, **nested}
    return {
        k: float(values[k])
        for k in keys
        if isinstance(k, str) and _SAFE_TAG.fullmatch(k) and _number(values.get(k))
    }


def scope_key(metadata):
    # Keep workspaces, explicit scopes and declared applicability separate.
    settings = _map(metadata.get("knowledge_settings"))
    return series_key(
        [
            metadata.get("project_id"),
            metadata.get("workspace_id"),
            settings.get("scope") or {},
            settings.get("applicability") or {},
        ]
    )


def _identity(spec, objective, contract, scope, domain):
    request = _map(spec.get("geometry_request"))
    reviewed = _map(contract.get("catalog_domain"))
    metric = str(
        objective.get("metric_name") or objective.get("primary_metric") or spec.get("metric_name") or ""
    ).lower()
    direction = objective.get("score_direction") or objective.get("direction") or spec.get("objective_direction")
    binding = objective.get("objective_hash") or spec.get("objective_hash") or ""
    if binding:
        metric, direction = "objective_score", "maximize"
    definition = _METRICS.get(metric)
    unit = (
        "1" if binding else objective.get("unit") or spec.get("unit") or (definition.unit if definition else "")
    )
    geometry = request.get("geometry_id") or spec.get("geometry_type") or ""
    size = request.get("specimen_size_mm") or spec.get("specimen_size_mm") or []
    size = [float(v) for v in size if _number(v)]
    controls = {
        k: float(v) if _number(v) else v for k in _CONDITIONS if (v := spec.get(k, request.get(k))) is not None
    }
    active = _coordinate_values(spec, contract)
    fixed = {k: v for k, v in _map(request.get("parameters")).items() if k not in active}
    return {
        "scope": scope,
        "fixed_inputs": series_key(fixed),
        "geometry": geometry,
        "size_mm": size,
        "conditions": controls,
        "domain": domain.get("id", ""),
        "package": domain.get("package_sha256", ""),
        "module": request.get("module_id", ""),
        "provider": request.get("provider_version", ""),
        "revision": reviewed.get("provider_sha256")
        or spec.get("source_fingerprint")
        or domain.get("source_fingerprint", ""),
        "representation": request.get("representation", ""),
        "family": reviewed.get("family_sha256", ""),
        "metric": metric,
        "unit": unit,
        "direction": direction,
        "objective_hash": binding,
    }


def _domain(spec):
    from workspaces.design.domains import domain_for_spec

    return domain_for_spec(spec)


def capture(state):
    try:
        return _capture(state)
    except (ValueError, TypeError, OSError, KeyError, AttributeError):
        _LOG.warning("Experiment history could not project this receipt", exc_info=True)
        return {}


def measurement_origin(spec, obs, source, equipment, handoff, run_id, loop_id):
    """Use the same receipt rules for live Knowledge and read-only archive reports."""
    fingerprint = _digest(_map(source.get("fingerprint")).get("sha256"))
    digest = _digest(source.get("sha256")) or fingerprint
    fidelity = obs.get("fidelity") or source.get("fidelity")
    if (
        _legacy_virtual(spec)
        or fidelity == "synthetic"
        or source.get("fidelity") == "synthetic"
        or str(source.get("source", "")).startswith("synthetic")
        or handoff.get("simulated")
        or handoff.get("synthetic")
        or equipment.get("synthetic")
        or equipment.get("simulated")
        or equipment.get("mode") == "simulator"
    ):
        origin = "synthetic"
    elif (
        fidelity in ("measured", "utm_high")
        and digest
        and handoff.get("validated") is True
        and handoff.get("run_id") == run_id
        and handoff.get("loop_id") == loop_id
        and handoff.get("specimen_id") == spec.get("specimen_id")
        and spec.get("specimen_id")
        and handoff.get("path") == source.get("path")
        and source.get("path")
        and digest == fingerprint == _digest(handoff.get("sha256"))
    ):
        origin = "measured"
    else:
        origin = "unverified"
    return origin, digest


def _capture(state):
    """Freeze actual input, provider revision, response identity and apparatus provenance."""
    spec, meta, analysis = state.current_experiment_spec, state.run_metadata, state.latest_analysis
    if not spec:
        return {}
    obs = _map(analysis.get("bo_observation"))
    source = _map(analysis.get("source"))
    equipment = _map(meta.get("equipment_result")) or _map(analysis.get("equipment_result"))
    handoff = _map(meta.get("equipment_handoff")) or _map(equipment.get("equipment_handoff"))
    origin, digest = measurement_origin(spec, obs, source, equipment, handoff, state.run_id, state.loop_count)
    contract = _map(meta.get("orchestrator_design_contract"))
    domain = _domain(spec)
    objective = obs or state.current_experiment_objective or _map(spec.get("objective_contract"))
    identity = _identity(spec, objective, contract, scope_key(meta), domain)
    return {
        "origin": origin,
        "raw_sha256": digest,
        "identity": identity,
        "coordinates": _coordinate_values(spec, contract)
        or {f["key"]: float(spec[f["key"]]) for f in domain.get("variables", []) if _number(spec.get(f["key"]))},
        "loop_id": state.loop_count,
        "specimen_id": spec.get("specimen_id"),
        "observation_id": obs.get("observation_id"),
        "domain_label": domain.get("label"),
        "loading_axis": _map(domain.get("simulation")).get("loading_axis"),
    }


def project_record(record):
    spec, quality = _map(record.get("parameters")), _map(record.get("quality"))
    item = _map(quality.get("experiment_evidence"))
    # Old ledgers have no equipment receipt. Do not promote them using mode alone.
    identity = item.get("identity") or _identity(
        spec, _map(spec.get("objective_contract")), {}, scope_key({}), {}
    )
    raw = _raw_hash(record)
    receipt_digest = _digest(item.get("raw_sha256"))
    digest = receipt_digest or raw
    origin = "synthetic" if _legacy_virtual(spec) else item.get("origin", "unverified")
    if origin not in ("synthetic", "unverified", "measured"):
        origin = "unverified"
    if origin == "measured" and (not receipt_digest or raw != receipt_digest):
        origin = "unverified"
    metric = identity["metric"]
    value = next((v for k, v in _map(record.get("metrics")).items() if k.lower() == metric), None)
    if not _number(value):
        value = None
    if not isinstance(identity.get("geometry"), str) or not isinstance(metric, str):
        raise TypeError("Invalid experiment series")
    warnings = [x for x in quality.get("warnings") or [] if isinstance(x, str) and _SAFE_TAG.fullmatch(x)]
    accepted = (
        origin == "measured"
        and quality.get("ok_for_bo") is True
        and value is not None
        and not quality.get("warnings")
        and identity.get("geometry")
        and identity.get("unit")
        and identity.get("direction") in ("minimize", "maximize")
        and len(identity.get("size_mm", [])) == 3
        and identity.get("conditions", {}).get("material")
        and (
            not _map(record.get("objective_evaluation")) or record["objective_evaluation"].get("feasible") is True
        )
    )
    variables = item.get("coordinates") if item else _coordinate_values(spec, {})
    # Unknown design coordinates cannot establish a replicate group.
    if not variables and not identity.get("family"):
        accepted = False
    return (
        series_key([record["run_id"], item.get("observation_id") or record["record_id"]]),
        series_key(identity),
        identity["scope"],
        record["run_id"],
        record["record_id"],
        identity["geometry"],
        metric,
        origin,
        digest,
        int(bool(accepted)),
        value,
        _serialize(variables or {}),
        _serialize(warnings),
    )


def current_series(state, spec, objective):
    contract = _map(state.run_metadata.get("orchestrator_design_contract"))
    objective = objective or state.current_experiment_objective or _map(spec.get("objective_contract"))
    return _identity(spec, objective, contract, scope_key(state.run_metadata), _domain(spec))
