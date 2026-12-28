"""Read archived cycle evidence without reconstructing or modifying a controller.

Timeline points end at the recording boundary. Durable owner results can be newer,
including after a resumed session. A result here never grants execution authority.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from experiments.removal import DISPOSAL_POSES
from utils.utm_summary import windowed_metrics
from utils.run_review import safe_child
from utils.run_review_artifacts import artifact_path

OWNERS = (
    "design",
    "specimen",
    "equipment",
    "manipulation",
    "vision",
    "analysis",
    "knowledge",
    "bo",
    "guardian",
)
_CORRUPT = (
    OSError,
    AttributeError,
    KeyError,
    IndexError,
    TypeError,
    ValueError,
    OverflowError,
    RecursionError,
)


def _require(condition):
    if not condition:
        raise ValueError("Inconsistent archive evidence")


def _child(root, name):
    path = safe_child(root, name)
    _require(path == root / name and not path.is_symlink())
    return path


def _read(path, limit=16_000_000):
    _require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit)
    obj = json.loads(path.read_bytes())
    _require(isinstance(obj, dict))
    return obj


def _identifier(value):
    _require(isinstance(value, str) and re.fullmatch(r"[\w.-]{1,144}", value))
    return value


def _num(value):
    if value is None:
        return None
    _require(type(value) in (int, float) and math.isfinite(value))
    return value


def _date(value):
    stamp = datetime.fromisoformat(value)
    _require(stamp.tzinfo is not None)
    return stamp


def _cycles(run):
    parent = _child(_child(run, "runtime"), "loops")
    if not parent.is_dir():
        return {}
    cycles = {}
    for path in parent.iterdir():
        match = re.fullmatch(r"loop-(\d{6})", path.name)
        if not match or not int(match[1]) or path.is_symlink() or not path.is_dir():
            continue
        # A terminal supervisor reflection can be archived at index N+1.
        if any((path / (k + "_agent")).is_dir() for k in OWNERS):
            cycles[int(match[1])] = path
    return dict(sorted(cycles.items()))


def _latest(run, loop, number, owner, stage):
    """A superseding attempt, even one still being written, invalidates a prior success."""
    name = owner + "_agent"
    directory = _child(loop, name)
    if not directory.is_dir():
        return None
    attempts = sorted(p for p in directory.iterdir() if re.fullmatch(r"attempt-\d{6}", p.name))
    if not attempts:
        return None
    stage.update(attempts=len(attempts), status="unverified")
    folder = _child(directory, attempts[-1].name)
    manifest = _child(folder, "manifest.json")
    record = _read(manifest)
    _require(
        record["schema"] == "atr.agent_artifact_execution.v1"
        and record["run_id"] == run.name
        and record["loop_number"] == number
        and record["loop_index"] == number - 1
        and record["stage"] == owner
        and record["agent"] == name
        and record["attempt_index"] == int(folder.name[8:])
        and record["manifest_path"] == manifest.relative_to(run).as_posix()
    )
    if record["status"] != "completed":
        if record["status"] in ("failed", "cancelled", "running"):
            stage["status"] = record["status"]
        return None
    result = _child(folder, "result.json")
    body = _read(result)
    _require(
        record["result_path"] == result.relative_to(run).as_posix()
        and _date(record["started_at"]) <= _date(record["finished_at"])
        and body["status"] == "completed"
        and isinstance(body["data"], dict)
    )
    stage.update(status="completed")
    return record, body["data"]


def _chain(records, *names):
    """The Design attempt begins with the previous part. Its output names this part."""
    selected = [records[k] for k in names]
    first = selected[0][0]
    part = _identifier(selected[0][1]["experiment_spec"]["specimen_id"])
    _require(first["experiment_id"] and selected[1][1]["specimen_result"]["specimen_id"] == part)
    last = _date(first["finished_at"])
    for row, payload in selected[1:]:
        _require(row["experiment_id"] == first["experiment_id"] and row["specimen_id"] == part)
        started = _date(row["started_at"])
        if row["stage"] == "manipulation" and started < last:
            # Only a physical return within this exact measurement permits
            # the removal archive to open before Equipment's review finishes.
            equipment, result = records["equipment"]
            proof = payload["utm_clear_execution"]["qm_platen_return"]
            measured = result["equipment_result"]
            _require(
                _date(equipment["started_at"]) <= _date(proof["at"]) <= started
                and proof["physical_contact"] is True
                and proof["run_id"] == row["run_id"] and proof["specimen_id"] == part
                and proof["loop_id"] == row["loop_index"]
                and proof["workflow_id"] and proof["workflow_id"] == result["equipment_workflow_execution_id"]
                and proof["test_no"] and proof["test_no"] == measured["identity"]["test_no"]
                and measured["mode"] == "live" and measured["status"] == "verified_complete"
                and measured["ok"] is True
            )
        else:
            _require(started >= last)
        last = max(last, _date(row["finished_at"]))
    return part


def archived_copy(run, manifest, key, suffix):
    """Locate the named copy. Its digest must be checked when the bytes are consumed."""
    (item,) = [a for a in manifest["artifacts"] if a.get("key") == key]
    _require(item["status"] == "copied" and re.fullmatch("[0-9a-f]{64}", item["sha256"]))
    relative = Path(item["path"])
    _require(
        relative.parent == Path(manifest["manifest_path"]).parent / "files"
        and relative.name.startswith(item["sha256"] + "_")
        and relative.suffix.lower() == suffix
    )
    path = artifact_path(run.parent, run.name, item["path"])
    _require(0 < path.stat().st_size == item["size_bytes"])
    return path, item["sha256"]


def _verified_copy(run, manifest, key, suffix):
    path, digest = archived_copy(run, manifest, key, suffix)
    _require(path.stat().st_size <= 128_000_000)
    with path.open("rb") as file:
        _require(hashlib.file_digest(file, "sha256").hexdigest() == digest)
    return path, digest


def _design(record, data):
    spec = data["experiment_spec"]
    params = (spec.get("geometry_request") or {}).get("parameters") or spec
    return dict(
        mode=_identifier(record["runtime_mode"]),
        geometry=_identifier(spec["geometry_type"]),
        existing_specimen=spec.get("existing_specimen") is True,
        **{k: _num(params.get(k)) for k in ("cell_size_mm", "wall_thickness_mm")},
    )


def _measurement(run, records, *, evidence=None):
    part = _chain(records, "design", "specimen", "equipment", "analysis")
    equipment = records["equipment"][1]
    result, handoff = equipment["equipment_result"], equipment["equipment_handoff"]
    mode = result["mode"]
    _require(
        mode in ("live", "simulator")
        and result["specimen_id"] == part
        and result["ok"] is True
        and result["status"] == "verified_complete"
        and handoff["status"] == "ready_for_analysis"
    )
    row, body = records["analysis"]
    analysis = body["analysis"]
    path, sha = _verified_copy(run, row, "result.analysis.source.path", ".csv")
    _require(analysis["ok"] is True and analysis["source"]["fingerprint"]["sha256"] == sha)
    if mode == "live":
        _require(
            handoff["specimen_id"] == part
            and handoff["run_id"] == run.name
            and handoff["ready_for_analysis"] is True
            and handoff["sha256"] == sha
        )
    elif handoff.get("sha256"):
        _require(handoff["sha256"] == sha)
    metrics_path, metrics_sha = _verified_copy(run, row, "result.analysis.analysis_artifacts.metrics", ".json")
    metrics, geometry = _read(metrics_path), analysis["specimen_geometry"]
    objective = analysis["bo_handoff"]["objective"]
    _require(
        metrics == analysis["utm_metrics"]
        and _num(analysis["objective_score"]) == _num(objective["score"])
    )
    trial = (result.get("identity") or {}).get("test_no")
    unit = objective.get("unit") or ""
    _require(isinstance(unit, str) and re.fullmatch(r"[\w ./·%³²°^-]{0,40}", unit))
    fields = (
        "peak_force_N",
        "displacement_at_peak_mm",
        "peak_force_limit_mm",
        "full_curve_peak_force_N",
        "full_curve_displacement_at_peak_mm",
        "specific_energy_absorption_J_per_g",
        "energy_absorption_limit_mm",
        "energy_absorption_limit_strain",
        "energy_absorption_mJ",
        "energy_absorption_50pct_mJ",
        "energy_density_50pct_MJ_per_m3",
    )
    if evidence is not None:
        evidence["raw"] = (path, sha)
        evidence["metrics"] = (metrics_path, metrics_sha)
    values = windowed_metrics(metrics)
    return dict(
        mode=mode,
        test_no=_identifier(trial) if trial else None,
        csv_sha256=sha,
        csv_url=f"/api/review/{run.name}/files/{quote(path.relative_to(run).as_posix())}?download=1",
        mass_g=_num(geometry.get("mass_g")),
        mass_source=_identifier(geometry.get("mass_source", "unknown")),
        metric=_identifier(objective["metric_name"]),
        unit=unit,
        score=objective["score"]
        if values.get("energy_absorption_limit_reached") is not False
        or objective["metric_name"]
        not in (
            "energy_density_50pct_MJ_per_m3",
            "specific_energy_absorption_J_per_g",
            "energy_absorption_50pct_mJ",
        )
        else None,
        **{k: _num(values.get(k)) for k in fields},
        **{
            k: values[k]
            for k in ("peak_force_limit_reached", "energy_absorption_limit_reached")
            if type(values.get(k)) is bool
        },
    )


def _clearance(records):
    part = _chain(records, "design", "specimen", "equipment", "manipulation", "vision")
    row, vision = records["vision"]
    clear = vision["utm_clear_execution"]
    pick = records["manipulation"][1]["utm_clear_execution"]
    verified = vision["utm_verification_2"]
    _require(
        clear["session_id"]
        and vision["requested_next_stage"] == "analysis"
        and clear["state"] == "done"
        and clear["success"] is True
        and verified["record"]["status"] == "clear"
        and verified["record"]["confirmed"] is True
    )
    for key, expected in {
        "run_id": row["run_id"],
        "specimen_id": part,
        "loop_id": row["loop_index"],
        "session_id": clear["session_id"],
    }.items():
        _require(pick[key] == clear[key] == verified[key] == expected)
    if (
        clear.get("simulated")
        or pick.get("simulated")
        or records["equipment"][1]["equipment_result"]["mode"] == "simulator"
    ):
        return "simulated"
    _require(clear["visual_clearance_confirmed"] is True)
    removal = clear.get("removal_evidence") or {}
    if (
        removal == pick.get("removal_evidence")
        and removal.get("source") == "mtc_terminal_disposal"
        and removal.get("robot_run_id")
        # Early left-arm records only named the original TR destination.
        and (removal.get("arm", "left"), removal.get("destination")) in DISPOSAL_POSES
    ):
        return "terminal_disposal"
    return "clear"


def _clear_frame(run, records):
    """Use the Vision owner's immutable image, even after a web restart."""
    row, result = records["vision"]
    record = result["utm_verification_2"]["record"]
    source = record["artifact"]["annotated_frame_path"]
    key = "result.annotated_frame_path"
    path, digest = _verified_copy(run, row, key, ".png")
    _require(source and any(a.get("key") == key and a.get("source_path") == source
                            for a in row["artifacts"]))
    return {"url": f"/api/review/{run.name}/files/{quote(path.relative_to(run).as_posix())}",
            "sha256": digest, "captured_at": _date(record["captured_at"]).isoformat()}


def _optimization(records):
    _chain(records, "design", "specimen", "equipment", "analysis", "knowledge", "bo")
    _require(isinstance(records["knowledge"][1]["knowledge"], dict))
    body = records["bo"][1]
    result = body["bo_result"]
    info = {
        "phase": _identifier(result["optimization_phase"]),
        "proposal": bool(result.get("next_design_request")),
    }
    if info["proposal"]:
        update = body.get("experiment_spec_update") or {}
        info.update(
            {k: _num(update[k]) for k in ("cell_size_mm", "wall_thickness_mm") if k in update}
        )
    return info


def _design_preview(run, cycles):
    """The Design-only continuation has its own manifest but did not start a second trial."""
    if len(cycles) < 2:
        return None
    n = max(cycles)
    loop = cycles[n]
    try:
        # Never hide an in-flight or interrupted physical cycle.
        if n - 1 not in cycles or any(
            (loop / (k + "_agent")).exists() or (loop / (k + "_agent")).is_symlink()
            for k in OWNERS
            if k != "design"
        ):
            return None
        proof = _read(_child(_child(run, "next_design"), "result.json"), 2_000_000)
        if not (
            proof.get("run_id") == run.name
            and proof.get("print_scheduled") is False
            and proof.get("status") == "ready"
            and proof.get("decision") == "accepted"
            and proof.get("agent") == "design_agent"
        ):
            return None
        previous, _ = _latest(run, cycles[n - 1], n - 1, "design", {})
        manifest, data = _latest(run, loop, n, "design", {})
        spec = data["experiment_spec"]
        _require(
            manifest["execution_id"]
            and manifest["execution_id"] == proof["execution_id"]
            and manifest["manifest_path"] == proof["manifest"]
            and manifest["experiment_id"]
            and manifest["experiment_id"] == previous["experiment_id"]
            and data["design_decision"]["status"] == "accepted"
            and spec["specimen_id"] == proof["specimen_id"]
            and spec["candidate_id"] == proof["candidate_id"]
        )
        return n
    except _CORRUPT:
        return None


def cycle_records(run, loop, number, stages):
    """Load the last attempt from each owner, including incomplete stages."""
    records = {}
    for name in OWNERS:
        stage = stages[name] = {"status": "missing", "attempts": 0}
        try:
            latest = _latest(run, loop, number, name, stage)
            if latest:
                records[name] = latest
        except _CORRUPT:
            stage["status"] = "unverified"
    return records


def cycle_outcome(root: Path, run_id: str, cycle: int | None = None):
    run = _child(root.resolve(), run_id)
    index = _read(_child(_child(run, "review"), "index.json"))
    _require(index.get("run_id") == run_id and isinstance(index.get("points"), list))
    cycles = _cycles(run)
    preview = _design_preview(run, cycles)
    trials = [i for i in cycles if i != preview]
    number = max(trials, default=None) if cycle is None else cycle
    summary = {
        "read_only": True,
        "run_id": run_id,
        "cycles": trials,
        "preview_cycle": preview,
        "cycle": number,
        "stages": {},
        "specimen_id": None,
        "design": None,
        "measurement": None,
        "clearance": "unconfirmed",
        "bo": None,
        "guardian": None,
        "recorded_at": None,
        "later_than_replay": False,
    }
    if number is None:
        return summary
    _require(number in cycles)
    records = cycle_records(run, cycles[number], number, summary["stages"])
    if records:
        last = max(_date(m["finished_at"]) for m, _ in records.values())
        summary["recorded_at"] = last.isoformat()
        try:
            summary["later_than_replay"] = last > _date(index["points"][-1]["timestamp"])
        except _CORRUPT:
            pass
    if number == preview:
        manifest, data = records["design"]
        summary.update(
            design=_design(manifest, data),
            specimen_id=_identifier(data["experiment_spec"]["specimen_id"]),
            clearance="not_started",
        )
        return summary
    # Keep evidence independent. A bad attachment cannot manufacture a result,
    # and an incomplete result cannot hide the last known removal status.
    try:
        summary["specimen_id"] = _chain(records, "design", "specimen")
        summary["design"] = _design(*records["design"])
    except _CORRUPT:
        pass
    try:
        summary["clearance"] = _clearance(records)
        if summary["clearance"] in ("clear", "terminal_disposal"):
            summary["clear_frame"] = _clear_frame(run, records)
    except _CORRUPT:
        pass
    try:
        summary["measurement"] = _measurement(run, records)
        summary["bo"] = _optimization(records)
        _chain(
            records, "design", "specimen", "equipment", "analysis", "knowledge", "bo", "guardian"
        )
        summary["guardian"] = _identifier(records["guardian"][1]["guardian"]["decision"])
    except _CORRUPT:
        pass
    return summary
