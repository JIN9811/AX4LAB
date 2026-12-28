"""Bind archived Design, simulator and optimization receipts for read-only playback."""

from __future__ import annotations

import re
from functools import lru_cache


def _map(value):
    return value if isinstance(value, dict) else {}


def _identity(row, rid, loop, sid):
    return (
        sid and row.get("run_id") == rid and row.get("specimen_id") == sid
        and str(row.get("loop_id")) in (str(loop), f"loop-{loop}")
    )


@lru_cache(maxsize=1)
def _registry():
    from workspaces.design.domains import DomainRegistry

    return DomainRegistry()


def design_domain(spec):
    """Read the active representation's public display fields. Never call a provider."""
    domain = _registry().for_spec(spec)
    if not domain:
        # A registered geometry can predate the optional domain manifest.
        from workspaces.design.catalog import parameter_schema

        request = _map(spec.get("geometry_request"))
        key = request.get("module_id"), request.get("geometry_id")
        record = _registry().catalog.geometries.get(key)
        if not record or record["version"] != request.get("provider_version"):
            return {}
        descriptor = record["descriptor"]
        mode = request.get("representation", descriptor["default_representation"])
        if mode not in descriptor["representations"]:
            return {}
        fields, _ = parameter_schema(descriptor, mode)
        domain = {"geometry_label": descriptor["label"], "representation": mode, "variables": fields}
    display = {key: domain[key] for key in (
        "id", "label", "module_id", "geometry_id", "geometry_label", "representation", "representation_label",
        "axes", "units", "objectives",
    ) if key in domain}
    display["variables"] = [
        {key: field[key] for key in ("key", "label", "type", "unit", "length", "options") if key in field}
        for field in domain["variables"]
    ]
    display["loading_axis"] = _map(domain.get("simulation")).get("loading_axis")
    display["loading_label"] = _map(domain.get("presentation")).get("loading_label")
    display["specimen_label"] = _map(domain.get("presentation")).get("specimen_label")
    return display


@lru_cache(maxsize=1)
def _anonymous_schemas():
    """Older campaign points can omit geometry identity. Match fields without guessing a family."""
    from workspaces.design.catalog import parameter_schema

    schemas = set()
    for record in _registry().catalog.geometries.values():
        descriptor = record["descriptor"]
        for mode in descriptor["representations"]:
            fields, _ = parameter_schema(descriptor, mode)
            keys = tuple(f["key"] for f in fields if f["type"] in ("number", "integer")
                         and descriptor.get("parameter_roles", {}).get(f["key"], "design") == "design")
            if keys:
                schemas.add(keys)
    return sorted(schemas, key=lambda keys: (-len(keys), keys))


def _coordinates(spec):
    domain = design_domain(spec)
    request = _map(spec.get("geometry_request", spec))
    values = _map(request.get("parameters", request.get("geometry_parameters", request)))
    keys = [field["key"] for field in domain.get("variables", [])
            if field["type"] in ("number", "integer")]
    def numeric(key):
        return type(values.get(key)) in (float, int) and abs(values[key]) <= 1e30

    if not domain and not any(k in spec for k in ("geometry_request", "geometry_type", "geometry_id")):
        keys = next((group for group in _anonymous_schemas() if all(map(numeric, group))), ())
    return {key: values[key] for key in keys if numeric(key)}


def campaign_preview(manifest, result, rid, loop, sid, relative):
    """A legacy campaign uses an archived candidate PNG, never the current selection."""
    card = _map(result.get("design_candidate"))
    spec = _map(result.get("experiment_spec"))
    enrolled = _map(card.get("experiment_spec"))
    cid = spec.get("candidate_id")
    coordinates = _coordinates(spec)
    if not (
        manifest.get("status") == "completed" and manifest.get("agent") == "design_agent"
        and card.get("schema") == "design_candidate.v1" and card.get("status") == "ready"
        and card.get("producer_agent") == "design_agent" and card.get("run_id") == rid
        and card.get("experiment_id") and card["experiment_id"] == manifest.get("experiment_id")
        and type(card.get("loop_index")) is int and card["loop_index"] == loop + 1
        and isinstance(cid, str) and re.fullmatch("[A-Za-z0-9_-]{1,160}", cid)
        and card.get("candidate_id") == enrolled.get("candidate_id") == cid
        and sid and card.get("specimen_id") == enrolled.get("specimen_id") == spec.get("specimen_id") == sid
        and spec.get("candidate_fingerprint")
        and spec["candidate_fingerprint"] == card.get("candidate_fingerprint") == enrolled.get("candidate_fingerprint")
        and re.fullmatch("[a-f0-9]{64}", str(spec.get("candidate_receipt_sha256")))
        and spec["candidate_receipt_sha256"] == enrolled.get("candidate_receipt_sha256")
        and coordinates == _coordinates(enrolled)
    ):
        return {}
    facts = {"parameters": coordinates}
    artifacts = manifest.get("artifacts")
    shots = [a for a in artifacts if _map(a).get("key") == "result.viewer_capture_path"] if isinstance(artifacts, list) else []
    if len(shots) != 1:
        return facts
    shot = shots[0]
    digest = shot.get("sha256")
    folder = relative.removesuffix("manifest.json")
    attempt = re.search(r"/attempt-([0-9]{6})/$", folder)
    if (
        attempt and int(attempt[1]) > 0 and shot.get("status") == "copied"
        and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
        and shot.get("path") == f"{folder}files/{digest}_viewer_capture.png"
        and str(shot.get("source_path")).replace("\\", "/").endswith(
            f"/runs/{rid}/design_candidates/{cid}/viewer_capture.png"
        )
    ):
        facts["_archived_preview"] = (int(attempt[1]), digest)
    return facts


def simulator_export(data, rid, loop, sid):
    """Check either the stacked workflow or the virtual bridge's typed handoff."""
    eq = _map(data.get("equipment_result"))
    raw = _map(data.get("raw_data_export"))
    receipt = _map(data.get("equipment_handoff"))
    gate = _map(data.get("handoff_eligibility"))
    digest = raw.get("sha256")
    if not (
        _identity(eq, rid, loop, sid) and eq.get("mode") == "simulator"
        and eq.get("ok") is True and eq.get("simulated") is True and eq.get("synthetic") is True
        and eq.get("actuation_performed") is False and not eq.get("failure_code")
        and raw.get("validated") is True and raw.get("actuation_performed", False) is False
        and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
        and not receipt.get("failure_code") and not gate.get("failure_code")
        and ("handoff_eligibility" not in data or gate.get("eligible") is True)
    ):
        return ""
    if "verified" in data:
        if (
            data["verified"] is True and receipt.get("ready_for_analysis") is True
            and receipt.get("sha256") == digest
            and all(
                record.get("run_id") == rid and record.get("specimen_id") == sid
                and ("loop_id" not in record or _identity(record, rid, loop, sid))
                for record in (raw, receipt)
            )
        ):
            return digest
        return ""
    readiness = _map(data.get("next_specimen_readiness"))
    if (
        eq.get("status") == "verified_complete"
        and receipt.get("schema") == "utm_data_ready.v1" and receipt.get("status") == "ready_for_analysis"
        and raw.get("path") and receipt.get("result_file") == raw["path"]
        and gate.get("eligible") is True and readiness.get("ready") is True
        and readiness.get("clearance_restored") is True and readiness.get("next_test_completed") is True
        and all(_identity(record, rid, loop, sid) and record.get("simulated") is True
                and record.get("actuation_performed") is False for record in (raw, gate, readiness))
    ):
        return digest
    return ""


def simulator_clearance(data, rid, loop, sid, stage):
    """Read the simulated clear task, including the separate result review by Vision."""
    clear = _map(data.get("utm_clear_execution"))
    replay = _map(clear.get("replay_evidence"))
    session = clear.get("session_id")
    if not (
        _identity(clear, rid, loop, sid) and clear.get("task_id") == "clear_utm_to_disposal"
        and isinstance(session, str) and re.fullmatch(r"utm-clear-[A-Za-z0-9_-]{1,96}", session)
        and clear.get("replay_execution_verified") is False and not clear.get("failure_code")
        and all(r.get("simulated") is True and r.get("actuation_performed") is False for r in (clear, replay))
    ):
        return ""
    if stage == "manipulation":
        if clear.get("state") == "waiting" and clear.get("success") is None and data.get("requested_next_stage") == "vision":
            return session
        return ""
    verification = _map(data.get("utm_verification_2"))
    record = _map(verification.get("record"))
    obs = _map(data.get("observation"))
    capture = _map(obs.get("utm_clear_verification"))
    review = _map(clear.get("manipulation_result_decision"))
    if (
        stage == "vision" and data.get("requested_next_stage") == "analysis"
        and clear.get("state") == "done" and clear.get("success") is True
        and _identity(verification, rid, loop, sid) and verification.get("session_id") == session
        and record.get("verification_index") == 2 and record.get("confirmed") is True
        and record.get("status") == "clear" and record.get("evidence") == capture
        and obs.get("specimen_id") == sid and capture.get("captured_at")
        and record.get("captured_at") == capture["captured_at"]
        and capture.get("simulated") is True and capture.get("actuation_performed") is False
        and capture.get("ok") is True and capture.get("status") == "clear"
        and capture.get("clear_confirmed") is True and capture.get("detected") is False
        and review.get("schema") == "manipulation_decision.v1" and review.get("owner") == "manipulation_agent"
        and review.get("run_id") == rid and str(review.get("loop_id")) == str(loop)
        and review.get("checkpoint") == "result_review" and review.get("scope_valid") is True
        and review.get("status") in ("deterministic_test", "accepted")
    ):
        return session
    return ""


def campaign_observation(data, rid, loop, sid, experiment, digest):
    """Expose only an accepted synthetic score for this sample and source curve."""
    point = _map(data.get("bo_observation"))
    coords = _coordinates(_map(point.get("parameters")))
    if not (
        experiment and sid and point.get("schema") == "bo_observation.v1"
        and point.get("run_id") == rid and point.get("experiment_id") == experiment
        and point.get("observation_id") == f"{rid}:{experiment}:loop-{loop}:analysis"
        and point.get("candidate_id") == sid and point.get("specimen_id", sid) == sid
        and point.get("producer_agent") == "analysis_agent" and point.get("consumer_agent") == "bo_agent"
        and point.get("status") == "ready" and point.get("ok_for_bo") is True
        and point.get("fidelity") == "synthetic"
        and digest and _map(point.get("source")).get("sha256") == digest
        and type(point.get("objective_score")) in (float, int) and abs(point["objective_score"]) < 1e30
        and coords
        and all(isinstance(point.get(k), str) and 0 < len(point[k]) <= 96 for k in ("metric_name", "unit"))
    ):
        return {}
    return dict(id=point["observation_id"], experiment=experiment, coordinates=coords,
                score=point["objective_score"], metric=point["metric_name"], score_unit=point["unit"],
                fidelity="synthetic")


def campaign_decision(data, rid, loop):
    report = _map(data.get("bo_result"))
    experiment = report.get("experiment_id")
    accepted = _map(report.get("observation_integrity")).get("accepted_observation_ids")
    phase = report.get("optimization_phase")
    if not (report.get("ok") is True and report.get("run_id") == rid
            and isinstance(experiment, str) and experiment and report.get("strategy") == "bo"
            and phase in ("initial_design", "acquisition", "final_report") and not report.get("catalog_search")
            and isinstance(accepted, list)
            and accepted.count(f"{rid}:{experiment}:loop-{loop}:analysis") == 1):
        return {}
    return {"campaign_experiment": experiment, "phase": phase}
