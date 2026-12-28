"""Compact evidence for the workcell view and native owner reads."""

from pathlib import Path

from app.virtual_lab_progress import trace
from mcp_tools.recorded_review import TOOLS, read_record, snapshot
from utils.run_outcomes import cycle_outcome

OWNERS = {
    "transfer": "manipulation",
    "remove": "manipulation",
    "measure": "equipment",
    "mass": "manipulation",
    "printer": "specimen",
    "planning": "orchestrator",
}


def _cell(root, run_id, cycle, sid, *, active=False):
    try:
        rows = trace(root, run_id, cycle - 1 if active else None)["cycles"]
    except (OSError, ValueError):
        return {}
    return next(
        (
            c
            for c in rows
            if c["loop"] + 1 == cycle
            and not c.get("preview")
            and (not sid or c.get("specimen_id") in (None, sid))
        ),
        {},
    )


def load_record(root, run_id, cycle):
    record = snapshot(root, run_id, cycle)
    record["cell"] = _cell(root, run_id, cycle, record.get("specimen_id"))
    return record


def station_summary(state):
    """Read existing reservations only. A job may still own the test cell after refill."""
    meta = getattr(state, "run_metadata", None) or {}
    queue = meta.get("specimen_pipeline") or {}
    if not queue or queue.get("run_id", state.run_id) != state.run_id:
        return None
    schedule = meta.get("workcell_schedule") or {}
    if schedule.get("run_id") != state.run_id:
        schedule = {}
    forecast = schedule.get("forecast") or {}
    progress = schedule.get("station_progress") or {}
    released = (schedule.get("equipment") or {}).get("released")
    result = {key: queue.get(key) for key in ("completed", "limit", "virtual", "hold")}
    result.update(printers={}, next_pickup=forecast.get("next_pickup"),
                  finish_s=forecast.get("finish_s"), unavailable=forecast.get("unavailable", []))
    estimates = {e["n"]: e for e in forecast.get("events", []) if e["stage"] == "print"}
    for row in queue.get("items", []):
        if row.get("status") == "accepted":
            continue
        n, station = row.get("ordinal"), row.get("station")
        if station not in ("printer_left", "printer_right"):
            continue
        if row.get("status") == "testing":
            result["testing"] = {"ordinal": n, "station": station}
            if released == n:
                continue
        item = {key: row.get(key) for key in ("ordinal", "status", "geometry_type", "specimen_id")}
        result["printers"][station] = item
        if item["status"] != "printing":
            continue
        sample = progress.get(station) or {}
        if (sample.get("ordinal") == n and sample.get("id")
                and sample["id"] == row.get("print_job_id")):
            item.update(percent=sample.get("percent"), sampled_at=sample.get("time"))
        estimate = estimates.get(n)
        if estimate and estimate.get("station") == station:
            item.update(finish_s=estimate.get("end_s"), source=estimate.get("source"))
    return result


def _route(state, stage):
    """Only the current step and its successor may leave the control plane."""
    meta = getattr(state, "run_metadata", None) or {}
    control = meta.get("latest_orchestrator_control_plane") or meta.get("orchestrator_control_plane") or {}
    if (stage in ("idle", "complete", "error", "failed", "stopped", "safe_stop", "emergency_stopped")
            or control.get("run_id", state.run_id) != state.run_id
            or control.get("experiment_id", getattr(state, "experiment_id", None)) != getattr(state, "experiment_id", None)
            or control.get("loop_id", state.loop_count) != state.loop_count):
        return {}
    route = control.get("route_state") or {}
    steps = [item for item in route.get("route") or [] if isinstance(item, dict) and item.get("stage")]
    i = next((i for i, item in enumerate(steps) if item["stage"] == stage), None)
    target = (control.get("next_action") or {}).get("next_stage") or route.get("next_recommended_stage")
    if not target or target == stage or control.get("stage", stage) != stage:
        target = steps[i+1]["stage"] if i is not None and i+1 < len(steps) else None
    result = {}
    if i is not None:
        result["task"] = str(steps[i].get("purpose") or "")[:140]
    if target and target != stage:
        step = next((item for item in steps[(i+1 if i is not None else 0):] if item["stage"] == target), {})
        result.update(next_stage=target, next_task=str(step.get("purpose") or "")[:140])
    return result


def project(root: Path, run_id, cycle, state):
    stage = getattr(state, "stage", "idle")
    stage = str(getattr(stage, "value", stage))
    active = (
        getattr(state, "run_id", None) == run_id
        and stage not in ("idle", "complete")
        and cycle in (None, getattr(state, "loop_count", 0) + 1)
    )
    if active:
        cycle = getattr(state, "loop_count", 0) + 1
    try:
        record = cycle_outcome(root, run_id, cycle)
    except (ValueError, OSError, RecursionError):
        if not active:
            raise
        record = {"run_id": run_id, "cycle": cycle, "stages": {}}
    if not active and record["cycle"] not in record["cycles"]:
        raise ValueError("Cycle not recorded.")
    spec = (getattr(state, "current_experiment_spec", None) or {}) if active else {}
    sid = spec.get("specimen_id") or record.get("specimen_id")
    if sid and record.get("specimen_id") and record["specimen_id"] != sid:
        record = {"run_id": run_id, "cycle": cycle, "stages": {}, "specimen_id": sid}
    cell = _cell(root, run_id, record["cycle"], sid, active=active)
    record["cell"] = cell
    agents = {t.owner: read_record(record, t) for t in TOOLS}
    events = cell.get("events") or []
    # Keep the last observation if the durable stage has not completed yet.
    missing = {k for k, v in agents.items() if v["stage_status"] == "missing"}
    for event in events:
        op = event["operation"]
        owner = OWNERS.get(op, op)
        if owner not in agents:
            continue
        item = agents[owner]
        item["last_operation"] = op
        item["last_status"] = event["status"]
        if owner in missing or (active and event is events[-1]):
            item["stage_status"] = event["status"]
    if active and stage == "specimen":
        context = getattr(state, "run_metadata", None) or {}
        fabrication = context.get("specimen_result") or {}
        assigned = fabrication.get("selected_printer") or {}
        if fabrication.get("run_id") == run_id and fabrication.get("loop_id") == cycle - 1:
            if assigned.get("label"):
                agents["specimen"]["name"] = assigned["label"]
            if fabrication.get("print_job_id"):
                agents["specimen"]["job"] = fabrication["print_job_id"]
    if active and stage in agents:
        agents[stage]["stage_status"] = "paused" if state.is_paused else "running"
    agents["orchestrator"] = {
        "stage_status": ("paused" if state.is_paused else "running") if active else "recorded",
        "stage": stage if active else (events[-1]["stage"] if events else None),
        "source": cell.get("source"),
        "mode": cell.get("mode"),
    }
    return {
        "run_id": run_id,
        "cycle": record["cycle"],
        "scope": "live" if active else "recorded",
        "mode": getattr(state, "mode", None) if active else cell.get("mode"),
        "route": _route(state, stage) if active else {},
        "steps": [{k: e.get(k) for k in ("operation", "stage", "station", "status", "released", "simulated_clearance", "at")}
                  for e in events[-24:]],
        "workcell": station_summary(state) if active else None,
        "agents": agents,
        "specimen_id": sid or cell.get("specimen_id"),
    }
