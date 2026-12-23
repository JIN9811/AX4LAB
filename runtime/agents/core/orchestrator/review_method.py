"""Project the scoped method and operator decisions for a narrow feedback-plan review."""
from copy import deepcopy
from hashlib import sha256
import json


def _select(record, fields):
    return {key: deepcopy(record[key]) for key in fields if key in record and record[key] is not None}


def retained_context(parent, pending, packet, *, original_request, boundary_request):
    parent_digest = packet["base"]["parent_digest"]
    if (pending.get("parent_digest") != parent_digest or parent.get("digest") != parent_digest
            or parent.get("revision") is None or parent["inverse_design"].get("response_digest") != packet["base"]["effective_digest"]):
        raise ValueError("The retained method is not bound to this reviewed design.")
    current = parent["protocol"]
    protocol = _select(current, ("question", "factors", "sampling", "replicates"))
    endpoints = current.get("endpoints", [])
    if not isinstance(endpoints, list) or len(endpoints) > 12:
        raise ValueError("The reviewed measurement endpoints exceed the clarification scope.")
    protocol["endpoints"] = []
    study = parent.get("study_reference") or {}
    for endpoint in endpoints:
        projection = _select(endpoint, ("metric", "unit", "method", "stage", "operation", "binding",
                                         "evidence_status", "parameters", "requires", "reference_material",
                                         "study_id", "study_sha256"))
        if endpoint.get("binding") == "registered_study_measurement" and (
                not study.get("study_id") or endpoint.get("study_id") != study["study_id"]
                or not study.get("sha256") or endpoint.get("study_sha256") != study["sha256"]
                or endpoint.get("method") != study.get("method")):
            raise ValueError("A reviewed measurement does not match its cited study and method.")
        protocol["endpoints"].append(projection)

    selected = {
        "parent": {"digest": parent_digest, "revision": parent["revision"],
                   "effective_digest": packet["base"]["effective_digest"]},
        "protocol": protocol,
        "design_basis": _select(parent["inverse_design"].get("design_basis") or {}, ("sampling_mode","initial_observations")),
        "operator_answers": [],
    }
    if study.get("study_id"):
        reference = _select(study, ("study_id", "sha256", "method"))
        reference.update(_select(study.get("history") or {}, ("parameter_bounds_mm", "specimen_dimensions_mm", "not_reported")))
        selected["study_reference"] = reference

    def add(source, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 2400:
            raise ValueError("A prior operator decision exceeds the bounded clarification context.")
        selected["operator_answers"].append({"source": source, "text": text,
                                             "sha256": sha256(text.encode("utf-8")).hexdigest()})

    for number, row in enumerate(parent.get("planning_brief", {}).get("clarifications", ())):
        add(f"parent.planning_brief.clarifications[{number}].answer", row["answer"])
    add("review.original_request", original_request)
    add("review.boundary_request", boundary_request)
    for number, row in enumerate(pending.get("prior_answers", ())):
        if row.get("requested_change") != pending["requested_change"]:
            raise ValueError("The prior operator answer belongs to a different clarification.")
        add(f"pending.prior_answers[{number}].answer", row["answer"])
    if len(selected["operator_answers"]) > 16 or len(json.dumps(selected, ensure_ascii=False).encode()) > 12_000:
        raise ValueError("The scoped method and decisions exceed the clarification context budget.")
    return selected


def decision_keys(packet):
    return ["boundary", *(f"phase_decisions.{source}.{field}" for source in sorted(packet["phase_choices"])
                          for field in ("priority", "protect", "phase", "waiting", "on_missing"))]
