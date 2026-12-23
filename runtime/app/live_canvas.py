"""Bounded display preferences. No module writes, execution hooks or device requests."""
from __future__ import annotations

import fcntl
import json
import logging
import math
import re

from app.live_card_registry import PAGES, cards_for
from app.live_slot_registry import RENDERERS
from orchestrator.experimental_setup import atomic_write_json


_LOG = logging.getLogger(__name__)
_TEXT = re.compile(r"[\w][\w .()·&+%-]{0,47}")
_MAX_BYTES = 1_000_000
_MAX_PROFILES = 12
_HISTORY = 12


class Conflict(ValueError):
    pass


def _text(value):
    return (isinstance(value, str) and _TEXT.fullmatch(value) and value.strip() == value
            and value not in {"__proto__", "constructor", "prototype"}
            and not re.search(r"sk-[\w-]{12,}|^bearer\s", value, re.I))


def _revision(number):
    return type(number) is int and 0 <= number < 2**53 - 1


def catalog_for(root):
    from app.live_presentation import _installed_live
    result = {}
    for key in dict.fromkeys([*PAGES, *RENDERERS]):
        if key not in {"guardian", "orchestrator", "knowledge"} and not (root / "modules" / key / "module.yaml").is_file():
            continue
        live = _installed_live(root, key)
        if cards := cards_for(key, live.get("slots", [])):
            result[key] = cards
    return result


def _check_pages(pages, catalog):
    if not isinstance(pages, dict) or len(pages) > 64:
        raise ValueError("Invalid canvas pages")
    for owner, rows in pages.items():
        if owner not in catalog or not isinstance(rows, list) or not 1 <= len(rows) <= 64:
            raise ValueError("Unknown agent or invalid card list")
        allowed = {c["id"]: c for c in catalog[owner] if not c["fixed"]}
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"id", "span", "hidden", "label", "density"}:
                raise ValueError("Invalid card fields")
            key = row["id"]
            if not isinstance(key, str) or key not in allowed:
                raise ValueError(f"{owner}: unknown, duplicate or protected card")
            card = allowed.pop(key)
            if (type(row["span"]) is not int or not card["min_span"] <= row["span"] <= card["max_span"]
                    or type(row["hidden"]) is not bool or row["density"] not in ("normal", "compact")
                    or not (row["label"] == "" or _text(row["label"]))):
                raise ValueError(f"{owner} / {key}: invalid width, visibility, density or label")
        if len(rows) == len(catalog[owner]) and all(row["hidden"] for row in rows):
            raise ValueError(f"{owner}: keep at least one card visible")


def _recorded_metrics(state, metrics):
    """Never fill a missing measurement from a different specimen, loop or run."""
    from objectives.metric_registry import DEFAULT_METRICS

    rows = (state.latest_analysis, (state.run_metadata or {}).get("analysis_report"))
    experiment = getattr(state, "experiment_id", "")
    spec = getattr(state, "current_experiment_spec", None)
    specimen = spec.get("specimen_id") if isinstance(spec, dict) else None
    sources = {(d.metric_id,d.unit):d.source_path.rsplit(".",1)[-1] for d in DEFAULT_METRICS}
    for row in rows:
        if not isinstance(row, dict) or not state.run_id or row.get("ok") is False:
            continue
        if (row.get("run_id",state.run_id) != state.run_id or row.get("experiment_id",experiment) != experiment
                or any(row.get(k,state.loop_count) != state.loop_count for k in ("loop_index","loop_id"))
                or row.get("specimen_id", specimen) != specimen):
            continue
        if "bo_observation" in row:
            obs = row["bo_observation"]
            if (not isinstance(obs, dict) or not experiment or obs.get("run_id") != state.run_id
                    or obs.get("experiment_id") != experiment or obs.get("candidate_id") != (specimen or experiment)
                    or obs.get("observation_id") != f"{state.run_id}:{experiment}:loop-{state.loop_count}:analysis"
                    or obs.get("fidelity") not in ("measured","utm_high")):
                continue
        elif (row.get("run_id") != state.run_id or row.get("loop_index", row.get("loop_id")) != state.loop_count
              or (specimen and row.get("specimen_id") != specimen) or row.get("fidelity") == "synthetic"):
            continue
        values = row.get("utm_metrics")
        if not isinstance(values, dict):
            continue
        recorded = {}
        for m in metrics:
            key = sources.get((m["metric"], m["unit"]))
            if key:
                value = values.get(key, values.get(m["metric"]))
                if type(value) in (int, float) and math.isfinite(value):
                    recorded[m["metric"]] = value
        return recorded
    return {}


def review_preview(controller, report):
    """Project the checked itinerary onto installed cards, never onto a run."""
    if (report.get("execution_enabled") is not False or not report.get("graph_compiled")
            or set(report["holds"]) - {"installed_graph", "operation_unbound", "science"}):
        raise Conflict("Recheck the current plan in ORC.")
    installed = catalog_for(controller._paths.runtime_root / "graphs")
    registry = controller._deps.agent_registry
    stages, catalog = [], {}
    for stage in report["stage_path"]:
        agent = report["capabilities"].get(stage, {}).get("owner")
        if not agent:
            continue
        module = registry.module_for_agent(agent)
        key = module.module_id if module else agent.removesuffix("_agent")
        if key in installed and agent in registry.names():
            stages.append({"stage": stage, "owner": key})
            catalog[key] = installed[key]
    if not stages:
        raise Conflict("No matching Live cards. Recheck the plan in ORC.")
    data = _read(controller._paths.memory_root / "live_canvas.json")
    name = data["active"]
    bindings = []
    for row in stages:
        cap = report["capabilities"][row["stage"]]
        for op in cap["operations"]:
            status = cap["availability"].get(op, {}).get("status") or "unknown"
            bindings.append({"stage":row["stage"], "operation":op, "status":status})
    return {"version":1, "revision":data["revision"], "active":name, "catalog":catalog,
            "profiles":{name:_project(data["profiles"][name], catalog)}, "history":[],
            "review":{"revision":report["revision"], "stages":stages, "holds":len(report["holds"]),
                      "hold_codes":report["holds"], "metrics":report["metrics"], "setup":report["setup"],
                      "bindings":bindings, "operations":report["operations"], "connections":report["connections"],
                      "recorded":_recorded_metrics(controller._state, report["metrics"]),
                      "cycle":controller._state.loop_count + 1,
                      "installed_match":report["installed_match"]}}


def _read(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return {"version": 1, "revision": 0, "active": "Default", "profiles": {"Default": {}}, "history": []}
    if len(raw) > _MAX_BYTES:
        raise ValueError("Canvas file is too large")
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {"version","revision","active","profiles","history"}
            or type(data["version"]) is not int or data["version"] != 1 or not _revision(data["revision"])
            or not _text(data["active"]) or not isinstance(data["profiles"], dict)
            or data["active"] not in data["profiles"] or len(data["profiles"]) > _MAX_PROFILES
            or not isinstance(data["history"], list) or len(data["history"]) > _HISTORY):
        raise ValueError("Invalid canvas file")
    return data


def _snapshot_catalog(owners):
    return {owner["id"]: cards_for(owner["id"], owner["slots"]) for owner in owners}


def validate_snapshot(canvas, owners):
    if (not isinstance(canvas, dict) or set(canvas) != {"version", "revision", "name", "pages"}
            or type(canvas["version"]) is not int or canvas["version"] != 1
            or not _revision(canvas["revision"]) or not _text(canvas["name"])):
        raise ValueError("Invalid canvas snapshot")
    _check_pages(canvas["pages"], _snapshot_catalog(owners))


def _project(pages, catalog):
    # A removed module or a slot omitted by Setup cannot be reintroduced.
    result = {}
    if not isinstance(pages, dict):
        raise ValueError("Invalid canvas pages")
    for owner, rows in pages.items():
        if owner not in catalog:
            continue
        permitted = {card["id"] for card in catalog[owner] if not card["fixed"]}
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Invalid canvas page")
        selected = [row for row in rows if row.get("id") in permitted]
        if selected:
            _check_pages({owner: selected}, catalog)
            result[owner] = selected
    return result


def projection(memory_root, owners):
    try:
        data = _read(memory_root / "live_canvas.json")
        if not data["revision"]:
            return None
        name = data["active"]
        pages = _project(data["profiles"][name], _snapshot_catalog(owners))
        return {"version": 1, "revision": data["revision"], "name": name, "pages": pages}
    except (OSError, ValueError, TypeError, RecursionError):
        _LOG.warning("Ignoring unreadable Live canvas; using module defaults.")
        return None


def read_profiles(memory_root, catalog):
    return _view(_read(memory_root / "live_canvas.json"), catalog)


def _view(data, catalog):
    profiles = {}
    history = []
    for name, pages in data["profiles"].items():
        if not _text(name):
            raise ValueError("Invalid stored profile name")
        profiles[name] = _project(pages, catalog)
    for entry in data["history"]:
        if (not isinstance(entry, dict) or set(entry) != {"name", "revision", "pages"}
                or not _revision(entry["revision"]) or not _text(entry["name"])):
            raise ValueError("Invalid profile history")
        history.append({**entry, "pages": _project(entry["pages"], catalog)})
    return {**data, "profiles": profiles, "history": history, "catalog": catalog}


def edit(memory_root, catalog, request, *, save):
    if (not isinstance(request, dict) or set(request) != {"revision", "name", "pages"}
            or not _text(request["name"]) or not _revision(request["revision"])):
        raise ValueError("Use a profile name of 1–48 characters and the current revision.")
    name = request["name"]
    _check_pages(request["pages"], catalog)
    if not save:
        return {"ok": True}
    memory_root.mkdir(parents=True, exist_ok=True)
    with (memory_root / "live_canvas.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = _read(memory_root / "live_canvas.json")
        if data["revision"] != request["revision"]:
            raise Conflict("Layout changed in another window. Reload before saving.")
        if name not in data["profiles"] and len(data["profiles"]) >= _MAX_PROFILES:
            raise ValueError("Profile limit reached. Choose an existing profile.")
        active = data["active"]
        previous = {"name": active, "revision": data["revision"], "pages": data["profiles"][active]}
        data["history"] = [previous, *data["history"][:_HISTORY - 1]]
        data["revision"] += 1
        data["active"] = name
        data["profiles"][name] = request["pages"]
        if len(json.dumps(data).encode()) > _MAX_BYTES:
            raise ValueError("Canvas storage limit reached")
        response = _view(data, catalog)
        atomic_write_json(memory_root / "live_canvas.json", data)
        return response
