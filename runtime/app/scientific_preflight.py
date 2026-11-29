"""Produce and recheck bounded, non-actuating owner evidence in a disconnected run."""

from experiments.disconnected_lab import verification_kit_enabled
import os
import time

from pydantic import BaseModel, ConfigDict, Field

from app.research_measurements import PRODUCERS
from device_bridges.serial_communication.errors import SerialError
from orchestrator.approval_binding import fingerprint
from tools.repository_layout.sandbox import require_boundary


class MeasurementScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str = Field(min_length=1, max_length=128)
    experiment_id: str = Field(min_length=1, max_length=128)
    specimen_id: str = Field(min_length=1, max_length=128)
    loop_count: int = Field(ge=0)
    objective_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    balance_profile_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


def require_scope(controller, selection):
    if not verification_kit_enabled():
        raise ValueError("Measurement preflight requires a disconnected workspace")
    require_boundary()
    state = controller._state
    if (state.run_id, state.experiment_id, (state.current_experiment_spec or {}).get("specimen_id"), state.loop_count) != (
            selection.run_id, selection.experiment_id, selection.specimen_id, selection.loop_count):
        raise ValueError("The selected research specimen or loop changed")
    service = controller._deps.agent_context.tools.resource("objective.service")
    binding = service.store.load_binding(state.run_id) if service is not None else None
    if binding is None or binding.objective_hash != selection.objective_hash:
        raise ValueError("The selected research objective changed")


def balance_snapshot(service, profile_id):
    if service is None:
        raise ValueError("The selected balance has no active owner")
    try:
        profile = service.store.get(profile_id)
        status = service.status(profile_id)
        latest = service.latest(profile_id)
        after = service.status(profile_id)
    except SerialError as exc:
        raise ValueError("CAS owner or profile is unavailable") from exc
    sample = latest.get("measurement") or {}
    if (profile["module_id"] != "cas_mwii_plus" or profile["settings"]["variant"] != "print_text"
            or status.get("state") != "connected" or latest.get("state") != "connected" or latest.get("stale")
            or after.get("receive_state") != "receiving" or after.get("needs_reconnect")
            or status.get("session_id") != after.get("session_id") or not after.get("session_id")
            or status.get("last_rx_at") != after.get("last_rx_at")
            or after.get("active_revision") != profile["revision"] or after.get("saved_revision") != profile["revision"]
            or sample.get("valid") is not True or sample.get("units", {}).get("weight") not in {"kg","g","mg"}
            or type(sample.get("sequence")) is not int or type(sample.get("received_at")) not in (float,int)):
        raise ValueError("CAS needs a fresh decoded mass channel on the selected session and revision")
    at = sample["received_at"]
    expires = at + profile["settings"]["stale_after_s"]
    if not at <= time.time() < expires:
        raise ValueError("The CAS channel sample expired")
    # A received sample proves channel availability only; the specimen still needs its own tare and gross receipt.
    return {"profile":profile_id, "revision":profile["revision"], "session":after["session_id"],
            "sequence":sample["sequence"], "received_at":at, "expires_at":expires}


def compression_snapshot(profile, offer):
    readiness = profile.get("readiness") or {}
    if (profile.get("profile", {}).get("profile_id") != offer["binding"]
            or readiness.get("ready_for_setup_test") is not True or readiness.get("blockers")
            or readiness.get("program_id") != offer["program"]):
        raise ValueError("The selected compression profile is unavailable for a setup test")
    # The passive workspace check attests configured software, never physical platen clearance.
    return {"profile":offer["binding"], "program":offer["program"], "status":readiness["status"],
            "profile_sha256":fingerprint(profile["utm_profile"].get("profile") or {}),
            "gates_sha256":fingerprint(readiness["gates"]), "connection_sha256":fingerprint(profile["connection"])}


def owner_sources(controller, selection, keys, serial_owner, profile_state):
    require_scope(controller, selection)
    offers, snapshots = {}, {}
    for key in keys:
        offer = PRODUCERS[key].resolve(controller, "test")
        if key == "specimen_mass" and selection.balance_profile_id:
            snapshot = balance_snapshot(serial_owner(), selection.balance_profile_id)
        elif key == "compression_curve":
            snapshot = compression_snapshot(profile_state(offer["binding"]), offer)
        else:
            raise ValueError(f"An explicit supported owner selection is required for {key}")
        offers[key], snapshots[key] = offer, snapshot
    return offers, snapshots


def owns_ready_report(record, operation):
    return (isinstance(record, dict) and record.get("source") == "recording_only"
            and record.get("owner") == "equipment_agent" and record.get("capability") == operation
            and bool(record.get("owner_selection")) and record.get("status") == "ready")


def publish(controller, selection, profile_id, serial_owner, profile_state):
    from app.scientific_review import measurement_plan

    require_scope(controller, selection)
    state = controller._state
    plan = measurement_plan(controller, controller._active_graph_config(), {})
    if not plan or plan["objective_hash"] != selection.objective_hash or not plan["requirements"] or any(not metric["protocol"] for metric in plan["metrics"]):
        raise ValueError("An activated objective with supported experimental protocols is required")
    if PRODUCERS["compression_curve"].resolve(controller, "test")["binding"] != profile_id:
        raise ValueError("Preflight must use the selected equipment profile")
    reports_by_owner = state.run_metadata.setdefault("availability_reports", {})
    if not isinstance(reports_by_owner, dict):
        raise ValueError("Malformed owner availability state")
    owner = reports_by_owner.setdefault("equipment_agent", {})
    if not isinstance(owner, dict):
        raise ValueError("Malformed equipment availability state")
    prior = {}
    for item in plan["requirements"].values():
        operation = (item.get("offer") or {}).get("operation")
        if not operation:
            raise ValueError("A bound device capability is unavailable")
        record = owner.get(operation)
        if record is not None and not owns_ready_report(record, operation):
            raise ValueError("Another owner decision must be reconciled before preflight")
        prior[operation] = record
    try:
        offers, snapshots = owner_sources(controller, selection, plan["requirements"], serial_owner, profile_state)
    except (KeyError, OSError, RuntimeError, ValueError):
        for operation, old in prior.items():
            if owner.get(operation) is old and owns_ready_report(old, operation):
                owner.pop(operation)
        raise
    now = time.time()
    reports = {}
    for key, offer in offers.items():
        snapshot = snapshots[key]
        operation = offer["operation"]
        report = {"owner":"equipment_agent","capability":operation,"status":"ready","run_id":state.run_id,
                  "cycle":state.loop_count,"specimen_id":selection.specimen_id,"mode":"test","source":"recording_only",
                  "binding":offer["binding"],"units":offer["units"],"offer_sha256":fingerprint(offer),
                  "observed_at":snapshot.get("received_at", now), "expires_at":min(now + 120, snapshot.get("expires_at", now + 120)),
                  "evidence_refs":["owner-preflight:" + fingerprint(snapshot)], "owner_selection":selection.model_dump()}
        reports[operation] = report
    require_scope(controller, selection)
    if any(owner.get(op) is not old or (old is not None and not owns_ready_report(old, op)) for op, old in prior.items()):
        raise ValueError("Equipment availability changed during preflight")
    owner.update(reports)
    return {"status":"ready_for_disconnected_review","evidence_refs":{k:v["evidence_refs"] for k,v in reports.items()}}


def recheck(controller, requirements, serial_owner, profile_state):
    reports = controller._state.run_metadata.get("availability_reports", {}).get("equipment_agent", {})
    selections = [reports.get(item["offer"]["operation"], {}).get("owner_selection") for item in requirements.values()]
    if not selections or not selections[0] or any(row != selections[0] for row in selections):
        raise ValueError("Current owner preflight evidence is required")
    selection = MeasurementScope.model_validate(selections[0])
    offers, snapshots = owner_sources(controller, selection, requirements, serial_owner, profile_state)
    now = time.time()
    latest = controller._state.run_metadata.get("availability_reports", {}).get("equipment_agent", {})
    for key, item in requirements.items():
        record = latest.get(offers[key]["operation"], {})
        reviewed = item["readiness"]
        if (record.get("status") != "ready" or record.get("owner_selection") != selection.model_dump()
                or any(record.get(field) != value for field, value in reviewed.items())
                or not reviewed["observed_at"] <= now < reviewed["expires_at"]):
            raise ValueError("The owner observation changed or expired before admission")
        if (item["offer"] != offers[key] or item["readiness"]["evidence_refs"] !=
                ["owner-preflight:" + fingerprint(snapshots[key])]):
            raise ValueError("Owner evidence changed. Repeat preflight and review.")
