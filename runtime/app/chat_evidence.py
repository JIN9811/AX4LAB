"""Read-only projection of retained state. No probes, runtime commands or raw paths."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from knowledge.credential_guard import admit_credential_free_text
from mcp_tools.source_tools import source_context
from utils.run_review import safe_child
from utils.run_review_artifacts import artifact_index

try:
    from app.live_card_registry import PAGES
except ModuleNotFoundError as exc:
    if exc.name != "app.live_card_registry":
        raise
    # Older Live installations expose agent state but no card registry.
    PAGES = {}

WORKSPACES = {
    "orchestrator": "/ide", "design": "/design", "specimen": "/printer",
    "vision": "/device-bridge/vision-utm", "manipulation": "/lerobot",
    "equipment": "/equipment/windows", "knowledge": "/knowledge", "bo": "/bo",
    "plc": "/plc", "serial": "/serial", "endpoints": "/llm-connections",
    "modules": "/module-management", "graph": "/ide/live-canvas",
}


def _fields(data, keys):
    if not isinstance(data, dict):
        return ""
    return " · ".join(f"{k}: {str(data[k])[:155]}" for k in keys.split()
                      if isinstance(data.get(k), (int, float, str)) and data[k] != "")


def _item(title, snippet, url="", level="record"):
    value = {"title": str(title)[:180], "snippet": str(snippet)[:680], "url": url, "level": level}
    admit_credential_free_text(str(value))
    return value


def _json(folder, filename):
    path = safe_child(folder, filename)
    with path.open("rb") as source:
        content = source.read(4_000_001)
    if len(content) > 4_000_000:
        raise ValueError("Review exceeds reading budget")
    row = json.loads(content)
    if not isinstance(row, dict):
        raise ValueError
    return row


def _archive(root, rid):
    folder = safe_child(safe_child(root, rid), "review")
    index = _json(folder, "index.json")
    if index.get("run_id") != rid or not isinstance(index.get("points"), list):
        raise ValueError
    return folder, index["points"]


def _snapshot(owner, rid, cycle):
    state = owner._state
    if rid == state.run_id and (not cycle or cycle == state.loop_count + 1):
        keys = ("experiment_evaluations", "device_health", "agent_status", "run_metadata",
                "latest_analysis", "current_experiment_spec", "stage", "is_paused", "stop_requested")
        data = {k: getattr(state, k, None) for k in keys}
        data["stage"] = getattr(state.stage, "value", state.stage)
        return data, {}, state.loop_count + 1, ""
    folder, points = _archive(Path(owner._deps.run_root), rid)
    point = next((r for r in reversed(points) if not cycle or r["cycle"] == cycle - 1), None)
    if not point:
        raise ValueError
    row = _json(folder, point["id"] + ".json")
    if row["run_id"] != rid or point["cycle"] != row["cycle"]:
        raise ValueError
    data = row["state"]
    if data.get("run_id", rid) != rid:
        raise ValueError
    data.update({k: point.get(k) for k in ("stage", "event", "timestamp")})
    return data, row.get("cards", {}), point["cycle"] + 1, "/replay?run_id=" + quote(rid)


def _in_scope(record, rid, number):
    return (isinstance(record, dict) and record.get("run_id") in (None, "", rid)
            and all(record.get(k) in (None, number-1) for k in ("loop_index", "loop_id")))


def _measurements(data, rid, number, agent=""):
    meta = data.get("run_metadata") or {}
    if agent in ("", "analysis"):
        for row in (data.get("latest_analysis"), meta.get("analysis_report")):
            if _in_scope(row, rid, number):
                details = _fields(row, "specimen_id objective_score uncertainty status")
                metrics = _fields(row.get("utm_metrics"), "peak_force_n max_force_n mass_g energy_j sea_j_g")
                if details or metrics:
                    yield _item("Analysis · last retained", " · ".join(filter(None, [details, metrics])))
                    break
    bo = meta.get("bo_agent")
    if agent in ("", "bo") and _in_scope(bo, rid, number):
        suggestion = bo.get("recommendation")
        if _in_scope(suggestion, rid, number):
            summary = _fields(suggestion, "candidate_id objective_score combined_score source_strategy why_this_candidate")
            if summary:
                yield _item("BO · last recommendation", summary, WORKSPACES["bo"])


def _results(data, rid):
    for row in (data.get("experiment_evaluations") or [])[-6:]:
        if not isinstance(row, dict) or row.get("run_id") not in (None, "", rid):
            continue
        values = [_fields(row, "specimen_id candidate_id objective_score score status source"),
                  _fields(row.get("objective"), "metric_name score unit"),
                  _fields(row.get("specimen_geometry"), "mass_g mass_source cell_size_mm wall_thickness_mm"),
                  _fields(row.get("parameters"), "cell_size_mm wall_thickness_mm relative_density")]
        if any(values):
            yield _item("Recorded evaluation", " · ".join(filter(None, values)))


def _items(owner, kind, query, rid, cycle, agent):
    if kind == "manuals":
        library = source_context(owner._deps.agent_context, query, top_k=3)
        return [_item(r["title"] or r["record_id"], r["body"], "/knowledge#manuals", "manual")
                for r in library["notes"][:3]]
    if kind == "workspace":
        return [_item(name, ", ".join(c.title for c in PAGES.get(name, ())) or "Workspace",
                      WORKSPACES.get(name, ""), "workspace")
                for name in dict.fromkeys([*PAGES, *WORKSPACES]) if not agent or name == agent]
    root = Path(owner._deps.run_root)
    if kind == "runs":
        rows = []
        for file in sorted(root.glob("*/review/index.json"), reverse=True)[:12]:
            name = file.parent.parent.name
            try:
                _, points = _archive(root, name)
                if points:
                    rows.append(_item(name, _fields(points[-1], "timestamp stage event"),
                                      "/replay?run_id=" + quote(name)))
            except (OSError, ValueError, KeyError):
                continue
        return rows
    if kind == "artifacts":
        _archive(root, rid)
        records = artifact_index(root, rid, paths=getattr(owner, "_paths", None))["artifacts"]
        return [_item(r["name"], _fields(r, "agent size_bytes captured_at"), r["download_url"], "artifact")
                for r in reversed(records) if (not cycle or r.get("loop_index") == cycle-1)
                and (not agent or agent in str(r.get("agent", "")))][:8]
    data, cards, number, url = _snapshot(owner, rid, cycle)
    label = f"{rid} · Cycle {number}"
    if kind == "run":
        rows = [_item(label, _fields(data, "stage event timestamp is_paused stop_requested"), url)]
        specimen = _fields(data.get("current_experiment_spec"), "specimen_id material geometry test_type")
        if specimen:
            rows.append(_item("Specimen", specimen))
        rows.extend(_results(data, rid))
        rows.extend(_measurements(data, rid, number))
        return rows
    if kind == "telemetry":
        return [_item(name, value, url, "last recorded") for name, value in
                list((data.get("device_health") or {}).items())[:12] if isinstance(value, str)]
    rows = []
    if kind in {"agents", "issues"}:
        if kind == "agents":
            rows.extend(_measurements(data, rid, number, agent))
        statuses = data.get("agent_status") or {}
        for name in dict.fromkeys([*statuses, *cards, *PAGES]):
            if agent and agent not in name:
                continue
            status = statuses.get(name)
            fields = status.model_dump() if hasattr(status, "model_dump") else status or {}
            if not _in_scope(fields, rid, number):
                continue
            if kind == "issues" and fields.get("success") is not False and fields.get("state") not in ("error","failed","blocked"):
                continue
            details = _fields(fields, "state last_run_time success mode")
            report = cards.get(name, {}).get("data", {})
            if not report:
                record = (data.get("run_metadata") or {}).get(f"latest_{name}_agent_report") or {}
                if record.get("run_id") == rid and record.get("loop_index", record.get("loop_id")) == number-1:
                    report = record
            summary = _fields(report, "specimen_id status summary decision reason_code next_action selected_candidate_id")
            if details or summary:
                rows.append(_item(name, " · ".join(filter(None, [details, summary])), url or WORKSPACES.get(name, "")))
        if kind == "issues" and data.get("stage") == "error":
            rows.append(_item(label, _fields(data, "stage event timestamp"), url))
    return rows


def local_evidence(owner, kind: str, query: str, *, run_id="", cycle=None, agent=""):
    rid = run_id or owner._state.run_id
    result = {"kind":kind, "status":"unavailable", "items":[], "private":True}
    try:
        rows = _items(owner, kind, query, rid, cycle, agent)
        if kind not in ("manuals", "workspace", "runs"):
            result["run_id"] = rid
            result["cycle"] = cycle
        return {**result, "items":rows[:18], "status":"ok" if rows else "empty"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return result
