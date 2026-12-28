"""Read-only, run-scoped workcell history for the Virtual Lab and Live surfaces."""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import json
import math
import hashlib
from pathlib import Path
import re
from statistics import median

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse

from app.run_recovery import run_directory
from app import virtual_lab_evidence as archive
from utils.utm_summary import windowed_metrics
from utils.test_mode_execution_profiles import is_resolved_all_virtual_bridge


def _map(v):
    return v if isinstance(v, dict) else {}


def _text(value, length=100):
    return str(value)[:length] if type(value) in (str, int) else ""


def _number(x):
    return type(x) in (float, int) and abs(x) <= 1e30 and math.isfinite(x)


def _file(run, relative, limit=12_000_000):
    path = run / relative
    if path.resolve() != path or not path.is_relative_to(run) or not path.is_file():
        raise FileNotFoundError("Evidence unavailable")
    stat = path.stat()
    if stat.st_size > limit:
        raise ValueError("Evidence is too large")
    return path, stat.st_ino, stat.st_mtime_ns, stat.st_size


def _belongs(data, rid, loop, sid):
    return (
        bool(sid)
        and data.get("run_id") == rid
        and data.get("specimen_id") == sid
        and str(data.get("loop_id")) in {str(loop), f"loop-{loop}"}
    )


def _number_fields(data, keys):
    return {k: data[k] for k in keys if _number(data.get(k))}


def _transfer(data, rid, loop, sid):
    """Project the recorded sample only. Never open a scale connection here."""
    robot = _map(data.get("manipulation"))
    research = _map(robot.get("research"))
    samples = _map(robot.get("measurements"))
    if (
        not _belongs(research, rid, loop, sid)
        or len(samples) != 1
        or robot.get("plan_only")
        or robot.get("measurement_error")
        or robot.get("status") not in (None, "SUCCEEDED")
    ):
        return {}
    sample = _map(next(iter(samples.values())))
    grams = sample.get("weight_g")
    if (
        sample.get("measurement_state") != "measured"
        or sample.get("measurement_error")
        or sample.get("unit") != "g"
        or sample.get("source") != "mtc_transfer"
        or not _number(grams)
        or grams <= 0
    ):
        return {}
    rows = sample.get("weight_samples")
    if not isinstance(rows, list) or len(rows) != 3:
        return {}
    values = [_map(r).get("grams") for r in rows]
    seq = [_map(r).get("sequence") for r in rows]
    stamps = [_map(r).get("received_at") for r in rows]
    at = sample.get("measurement_at")
    if (
        not all(_number(x) for x in values + stamps + [at])
        or not all(type(i) is int for i in seq)
        or seq != sorted(set(seq))
        or stamps != sorted(set(stamps))
        or not stamps[-1] <= at <= stamps[0] + 12
        or any(r.get("stable") is False for r in rows)
        or max(values) - min(values) > 0.100000001
        or abs(grams - median(values)) > 0.000001
    ):
        return {}
    return dict(
        mass_g=grams,
        sample_at=at,
        job=_text(research.get("print_job_id")),
        side=_text(sample.get("assigned_side")),
    )


def _design(spec, rid, sid, mode):
    from workspaces.design.engine import request_sha256

    request = _map(spec.get("geometry_request"))
    domain = archive.design_domain(spec)
    fields = domain.get("variables", [])
    values = _map(request.get("parameters"))
    details = dict(
        geometry=_text(spec.get("geometry_type") or request.get("geometry_id")),
        domain=domain,
        parameters=_number_fields(
            values, (f["key"] for f in fields if f["type"] in ("number", "integer"))
        ),
        supplied=spec.get("existing_specimen") is True
        or spec.get("geometry_role") == "reference_only",
        virtual=is_resolved_all_virtual_bridge(spec, mode=mode),
    )
    # Keep vectors and categorical settings separate from numeric search coordinates.
    options = {}
    for field in fields:
        key = field["key"]
        value = values.get(key)
        if field["type"] == "boolean" and type(value) is bool:
            options[key] = value
        elif field["type"] == "enum" and value in field["options"]:
            options[key] = _text(value)
        elif (field["type"] == "vector" and isinstance(value, list)
              and len(value) == field["length"] and all(_number(x) for x in value)):
            options[key] = value
    if options:
        details["options"] = options
    size = request.get("specimen_size_mm") or spec.get("specimen_size_mm")
    if isinstance(size, list) and len(size) == 3 and all(_number(x) and x > 0 for x in size):
        details["dimensions_mm"] = size
    receipt = _map(spec.get("geometry_receipt"))
    identity = _map(receipt.get("identity"))
    if (
        request
        and receipt.get("ok") is True
        and receipt.get("final_geometry_valid") is True
        and receipt.get("request") == request
        and receipt.get("request_sha256") == request_sha256(request)
        and identity.get("run_id") == rid
        and identity.get("specimen_id") == sid
        and identity.get("candidate_id")
        and identity["candidate_id"] == spec.get("candidate_id")
    ):
        details["_request"] = receipt["request_sha256"]
        details["_experiment"] = identity.get("experiment_id")
        render = _map(_map(spec.get("geometry_result")).get("render_receipt"))
        digest = _text(render.get("image_sha256"))
        if render.get("identity") == identity and re.fullmatch("[0-9a-f]{64}", digest):
            details["_render"] = digest
    return details


@lru_cache(maxsize=128)
def _png(signature):
    raw = signature[0].read_bytes()
    return hashlib.sha256(raw).hexdigest() if raw.startswith(b"\x89PNG\r\n\x1a\n") else ""


def _image(run, c):
    expected = c.pop("_render", "")
    sid = c["specimen_id"]
    archived = c.pop("_archived_preview", None)
    if archived and not expected:
        attempt, digest = archived
        relative = (f"runtime/loops/loop-{c['loop'] + 1:06d}/design_agent/"
                    f"attempt-{attempt:06d}/files/{digest}_viewer_capture.png")
        try:
            if _png(_file(run, relative)) == digest:
                c.update(image_sha256=digest, design_attempt=attempt)
        except (ValueError, OSError):
            pass
    if expected and re.fullmatch("[a-zA-Z0-9_-]{1,160}", sid):
        try:
            if _png(_file(run, f"planning/{sid}/specimen_preview.png")) == expected:
                c["image_sha256"] = expected
        except (ValueError, OSError):
            pass


def _search(data, rid, loop, sid):
    from orchestrator.approval_binding import fingerprint

    report = _map(data.get("bo_result"))
    row = _map(report.get("catalog_observation"))
    search = _map(report.get("catalog_search"))
    parameter = _text(search.get("parameter"))
    phase = report.get("optimization_phase")
    bounds = search.get("bounds")
    if not (
        report.get("ok") is True
        and report.get("run_id") == rid == row.get("run_id")
        and report.get("experiment_id")
        and report["experiment_id"] == row.get("experiment_id")
        and row.get("specimen_id") == sid
        and sid
        and row.get("ordinal") == loop + 1
        and phase in ("scheduled_design", "awaiting_observations", "propose_design", "final_report")
        and _number(row.get("score"))
        and row.get("digest") == fingerprint({k: v for k, v in row.items() if k != "digest"})
    ):
        return {}
    details = dict(
        score=row["score"],
        metric=_text(row.get("metric_name")),
        score_unit=_text(row.get("unit"), 24),
        phase=phase,
        origin=_text(search.get("phase")),
        fidelity=_text(row.get("fidelity")),
    )
    if search:
        if not (
            search.get("index") == loop + 1 and parameter and row.get("variable") == parameter
            and search.get("search_id") and row.get("catalog_search_id") == search["search_id"]
            and _number(row.get("value")) and isinstance(bounds, list) and len(bounds) == 2
            and all(_number(x) for x in bounds) and bounds[0] <= row["value"] <= bounds[1]
        ):
            return {}
        details.update(parameter=parameter, value=row["value"], unit=_text(search.get("unit"), 24))
    else:
        # A scheduled catalog specimen has an objective but no acquisition coordinate.
        accepted = _map(report.get("observation_integrity")).get("accepted_observation_ids")
        if not (
            report.get("strategy") == "scheduled_design" and phase != "propose_design"
            and not row.get("catalog_search_id") and row.get("observation_id")
            and isinstance(accepted, list) and accepted.count(row["observation_id"]) == 1
        ):
            return {}
        details["scheduled"] = True
    proposal = _map(report.get("next_design_request"))
    if (
        phase == "propose_design"
        and proposal.get("schema") == "catalog_acquisition.v1"
        and proposal.get("search_id") == search["search_id"]
        and _number(proposal.get("value"))
        and bounds[0] <= proposal["value"] <= bounds[1]
        and proposal["value"] != row["value"]
        and type(proposal.get("index")) is int
        and 1 <= proposal["index"] <= 100
        and row["digest"] in (proposal.get("accepted") or [])
        and proposal.get("digest")
        == fingerprint({k: v for k, v in proposal.items() if k != "digest"})
    ):
        details.update(next_value=proposal["value"], next_ordinal=proposal["index"])
    return dict(
        search=details,
        raw=row.get("sha256"),
        request=row.get("request_sha256"),
        experiment=row["experiment_id"],
    )


def _extract(op, data, rid, loop, sid, mode):
    if op == "design":
        spec = _map(data.get("experiment_spec"))
        if spec.get("specimen_id") != sid:
            return {}
        return _design(spec, rid, sid, mode)
    if op == "bo":
        return _search(data, rid, loop, sid)
    if op == "specimen":
        spec = _map(data.get("specimen_result"))
        if not _belongs(spec, rid, loop, sid):
            return {}
        result = _map(spec.get("print_result"))
        job = spec.get("print_job_id") or _map(result.get("post_publish_status")).get("task_id")
        action = _text(result.get("post_print_action"))
        if result.get("print_body_skipped") is True:
            action = "lower_only" if action == "lower_bed" else "skipped"
        return dict(
            job=_text(job),
            action=action,
            name=_text(_map(spec.get("selected_printer")).get("label")),
            station=_text(_map(spec.get("selected_printer")).get("station")),
        )
    if op == "transfer" and mode == "live":
        return _transfer(data, rid, loop, sid)
    if op in ("measure", "equipment"):
        equipment = _map(data.get("equipment_result"))
        if mode == "test" and equipment.get("mode") == "virtual":
            return {"virtual": True}
        raw = _map(data.get("raw_data_export"))
        receipt = _map(data.get("equipment_handoff"))
        digest = _text(raw.get("sha256"))
        if mode == "test" and (verified := archive.simulator_export(data, rid, loop, sid)):
            return {"virtual": True, "_virtual_sha256": verified}
        if (
            mode == "live"
            and equipment.get("mode") == "live"
            and data.get("verified") is True
            and all(
                _belongs(x, rid, loop, sid) and x.get("validated") is True for x in (raw, receipt)
            )
            and receipt.get("ready_for_analysis") is True
            and receipt.get("sha256") == digest
            and re.fullmatch("[0-9a-f]{64}", digest)
        ):
            return {"raw_sha256": digest, "_raw": _text(raw.get("path"), 768)}
    if op == "analysis":
        a = _map(data.get("analysis"))
        if a.get("ok") is not True:
            return {}
        values = windowed_metrics(_map(a.get("utm_metrics")))
        metrics = _number_fields(
            values,
            (
                "peak_force_N",
                "peak_force_limit_mm",
                "displacement_at_peak_mm",
                "full_curve_peak_force_N",
                "full_curve_displacement_at_peak_mm",
                "energy_absorption_mJ",
                "energy_absorption_limit_mm",
                "energy_absorption_limit_strain",
            ),
        )
        for name in (
            "peak_force_limit_reached",
            "energy_absorption_limit_reached",
            "energy_density_limit_reached",
        ):
            if type(values.get(name)) is bool:
                metrics[name] = values[name]
        if (
            metrics.get("energy_absorption_limit_reached") is True
            and metrics.get("energy_absorption_limit_strain") == 0.5
            and metrics.get("energy_absorption_limit_mm", 0) > 0
        ):
            metrics.update(
                _number_fields(
                    values,
                    (
                        "energy_absorption_50pct_mJ",
                        "specific_energy_absorption_J_per_g",
                    ),
                )
            )
            if metrics.get("energy_density_limit_reached") is True:
                metrics.update(_number_fields(values, ("energy_density_50pct_MJ_per_m3",)))
        raw = _map(a.get("utm_curve")).get("preview")
        points = [
            [r["displacement_mm"], r["force_N"]]
            for r in (raw if isinstance(raw, list) else [])
            if isinstance(r, dict)
            and _number(r.get("displacement_mm"))
            and _number(r.get("force_N"))
        ]
        if len(points) > 400:
            points = [points[round((len(points) - 1) * i / 399)] for i in range(400)]
        return dict(
            source=_text(_map(a.get("source")).get("sha256")), metrics=metrics, curve=points
        )
    return {}


@lru_cache(maxsize=256)
def _cached(manifest, result, rid, loop, sid, mode, stage, op, eid, relative, input_sid):
    m = _map(json.loads(manifest[0].read_bytes()))
    if (
        m.get("run_id") != rid
        or m.get("loop_index") != loop
        or m.get("execution_id") != eid
        or m.get("stage") != stage
        or m.get("runtime_mode") != mode
        or m.get("manifest_path") != relative
        or m.get("result_path") != relative.removesuffix("manifest.json") + "result.json"
        or (
            m.get("specimen_id") != (input_sid if input_sid is not None else sid)
            and not (stage == "design" and input_sid is None and not m.get("specimen_id"))
        )
    ):
        raise ValueError("Receipt identity changed")
    payload = _map(json.loads(result[0].read_bytes()))
    if payload.get("status") != "completed":
        return {}
    data = _map(payload.get("data"))
    if mode == "test" and op in ("manipulation", "vision"):
        proof = archive.simulator_clearance(data, rid, loop, sid, stage)
        if proof and m.get("experiment_id") and m.get("agent") == stage + "_agent":
            return {"_simulation": (m["experiment_id"], proof)}
        return {}
    facts = _extract(op, data, rid, loop, sid, mode)
    if op == "design" and facts and not _map(data.get("experiment_spec")).get("geometry_request"):
        facts.update(archive.campaign_preview(m, data, rid, loop, sid, relative))
    if mode == "test" and op == "analysis" and facts:
        facts["_observation"] = archive.campaign_observation(
            data, rid, loop, sid, m.get("experiment_id"), facts.get("source")
        )
    if mode == "test" and op == "bo" and not facts:
        decision = archive.campaign_decision(data, rid, loop)
        if decision and decision["campaign_experiment"] == m.get("experiment_id"):
            return decision
    return facts


def _evidence(run, r, loop, sid, *, input_sid=None):
    relative = _text(r.get("manifest"), 360)
    op = r["operation"]
    if op in ("manipulation", "vision") and r["mode"] != "test":
        return {}
    if not relative or op not in (
        "manipulation",
        "vision",
        "design",
        "specimen",
        "transfer",
        "measure",
        "equipment",
        "analysis",
        "bo",
    ):
        return {}
    stage = {"transfer": "manipulation", "measure": "equipment"}.get(op, op)
    if (
        not r.get("execution_id")
        or stage != r["stage"]
        or not re.fullmatch(
            rf"runtime/loops/loop-{loop + 1:06d}/{stage}_agent/attempt-[0-9]+/manifest\.json",
            relative,
        )
    ):
        raise ValueError("Unbound manifest")
    return _cached(
        _file(run, relative),
        _file(run, relative.removesuffix("manifest.json") + "result.json"),
        run.name,
        loop,
        sid,
        r["mode"],
        stage,
        op,
        r["execution_id"],
        relative,
        input_sid,
    )


def _fold(c, event, facts):
    op, status = event["operation"], event["status"]
    completed = status == "completed"
    index = len(c["events"])
    evidence = c.setdefault("evidence_at", {})
    if op in ("measure", "equipment", "analysis", "bo") and status == "running":
        c.pop("search", None)
        if op != "bo":
            c.pop("_observation", None)
        if op == "analysis":
            for field in ("metrics", "curve", "curve_source"):
                c.pop(field, None)
            if c["source"] == "measured":
                c["source"] = c["mode"]
    if op == "design" and completed and facts:
        for field in ("_render", "_archived_preview", "_request", "_experiment", "dimensions_mm",
                      "options", "search"):
            c.pop(field, None)
        evidence["design"] = index
        c.update({k: v for k, v in facts.items() if k != "virtual"})
        if facts.get("virtual"):
            c["source"] = "virtual"
    elif op == "specimen" and status in ("waiting", "completed"):
        evidence["printer"] = index
        station = event.get("station") or facts.get("station", "")
        c["printer"] = {**facts, "station": station}
    elif (
        op == "transfer"
        and completed
        and facts
        and facts["job"]
        and facts["job"] == c.get("printer", {}).get("job")
    ):
        evidence["mass"] = index
        c.update(mass_g=facts["mass_g"], sample_at=facts["sample_at"], side=facts["side"])
    elif op in ("equipment", "measure"):
        if status == "running":
            for key in ("raw_sha256", "_virtual_sha256", "_path", "metrics", "curve", "curve_source"):
                c.pop(key, None)
            if c["source"] in ("measured", "virtual"):
                c["source"] = c["mode"]
        if completed and facts.get("virtual"):
            c["source"] = "virtual"
            if facts.get("_virtual_sha256"):
                c["_virtual_sha256"] = facts["_virtual_sha256"]
        if completed and facts.get("raw_sha256"):
            c.update(raw_sha256=facts["raw_sha256"], _path=facts["_raw"])
    elif op == "analysis" and completed and facts:
        measured = c.get("raw_sha256") and facts["source"] == c["raw_sha256"]
        virtual = c["source"] == "virtual" and (
            not c.get("_virtual_sha256") or facts["source"] == c["_virtual_sha256"]
        )
        if measured or virtual:
            evidence["analysis"] = index
            c.update(metrics=facts["metrics"], curve=facts["curve"], curve_source="preview")
            if measured:
                c["source"] = "measured"
            elif c.get("_virtual_sha256") and facts.get("_observation"):
                c["_observation"] = facts["_observation"]
    elif op == "bo" and completed and facts.get("campaign_experiment"):
        point = c.get("_observation") or {}
        params = c.get("parameters") or {}
        if (point and point["experiment"] == facts["campaign_experiment"]
                and c["source"] == "virtual" and "analysis" in evidence
                and not c.get("supplied")
                and all(k not in params or params[k] == v for k, v in point["coordinates"].items())):
            evidence["bo"] = index
            c["search"] = {k: v for k, v in point.items() if k not in ("id", "experiment")}
            c["search"]["phase"] = facts["phase"]
    elif op == "bo" and completed and facts:
        search = facts["search"]
        actual = (
            c["source"] == "measured"
            and facts["raw"] == c.get("raw_sha256")
            and search["fidelity"] in ("measured", "utm_high")
        )
        virtual = c["source"] == "virtual" and search["fidelity"] in ("synthetic", "virtual")
        if (
            (actual or virtual)
            and "analysis" in evidence
            and c.get("_request")
            and c["_request"] == facts["request"]
            and c.get("_experiment") == facts["experiment"]
            and (search.get("scheduled") or c["parameters"].get(search["parameter"]) == search["value"])
            and not c["supplied"]
        ):
            evidence["bo"] = index
            c["search"] = search
    # The simulator writes two agent receipts instead of a physical station release.
    # Pair only a pending clear with its next matching Vision result after a verified export.
    if c["mode"] == "test":
        pending = c.pop("_pending_simulation", None)
        if c.get("_virtual_sha256") and c["source"] == "virtual":
            proof = facts.get("_simulation")
            if op == "manipulation" and status == "waiting" and proof:
                event["simulated_clearance"] = "pending"
                c["_pending_simulation"] = proof
            elif op == "vision" and pending:
                if status == "running" and c["events"][-1].get("simulated_clearance") == "pending":
                    c["_pending_simulation"] = pending
                elif completed and proof == pending:
                    event["simulated_clearance"] = "confirmed"
    if op == "vision" and completed and event.get("released"):
        c["released"] = True
    if op in ("remove", "transfer") and status == "running":
        c["released"] = False
    c["events"].append(event)


@lru_cache(maxsize=24)
def _series(signature, digest):
    from utils.utm_csv import parse_utm_csv_bytes

    data = signature[0].read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Changed measurement export")
    rows, report = parse_utm_csv_bytes(data)
    if not report.get("ok"):
        raise ValueError("Unusable compression curve")
    points = [
        [r["displacement_mm"], r["force_N"]]
        for r in rows
        if _number(r.get("displacement_mm")) and _number(r.get("force_N"))
    ]
    count = len(points)
    if count <= 512:
        return count, points
    # Preserve each bucket's force extrema in acquisition order, including very brief peaks.
    keep = {0, count - 1}
    for start in range(0, count, math.ceil(count / 252)):
        indices = range(start, min(count, start + math.ceil(count / 252)))
        keep.add(min(indices, key=lambda i: points[i][1]))
        keep.add(max(indices, key=lambda i: points[i][1]))
    return count, [points[i] for i in sorted(keep)]


def _curve(run, c):
    path = c.pop("_path", "")
    if not path or c["source"] != "measured":
        return
    try:
        base = run.parent.parent / "artifacts" / "equipment"
        relative = Path(path).relative_to(base)
        if (
            len(relative.parts) < 3
            or relative.parts[1] != run.name
            or relative.suffix.lower() != ".csv"
        ):
            return
        count, points = _series(_file(base, relative), c["raw_sha256"])
        if points:
            c.update(curve=points, point_count=count, curve_source="csv")
    except (OSError, TypeError, KeyError, ValueError, OverflowError, IndexError):
        c["raw_changed"] = True


def trace(root, rid, focus_loop=None):
    """Use receipt order, including retries. No interpolation, replay or owner calls."""
    run = run_directory(root, rid, exact_child=True)
    file, *_ = _file(run, "workcell.jsonl", 16_000_000)
    cycles = {}
    incomplete = False
    design_inputs = {}
    with file.open("rb") as stream:
        for n, line in enumerate(stream):
            if n >= 16000:
                incomplete = True
                break
            try:
                row = json.loads(line)
                if (
                    not isinstance(row, dict)
                    or row.get("run_id") != rid
                    or not re.fullmatch("[0-9]{1,7}", str(row.get("loop_id")))
                    or not all(
                        type(row.get(k)) is str and 0 < len(row[k]) <= 96
                        for k in ("stage", "operation", "mode", "status", "at")
                    )
                ):
                    raise ValueError("Invalid receipt")
                datetime.fromisoformat(row["at"])
                idx = int(row["loop_id"])
                # Live HUD polls need only the current loop's linked evidence.
                # Keep the full receipt pass for review and cross-cycle comparisons.
                if focus_loop is not None and idx != focus_loop:
                    continue
                sid = _text(row.get("specimen_id"), 196)
                mode = row["mode"]
                c = cycles.setdefault(
                    idx,
                    dict(
                        loop=idx,
                        mode=mode,
                        source=mode,
                        specimen_id=sid,
                        events=[],
                        released=False,
                        preview=False,
                    ),
                )
                # Design starts with the previous candidate and returns a new
                # specimen. Only the paired execution can change that identity.
                design = row["stage"] == row["operation"] == "design"
                pair = (row.get("id"), row.get("graph_id"), row.get("graph_hash"))
                if design and row["status"] == "running" and not c["events"]:
                    design_inputs[idx] = (pair, sid)
                previous = design_inputs.get(idx)
                changing = bool(sid and c["specimen_id"] and sid != c["specimen_id"])
                if changing and not (
                    design and row["status"] == "completed" and len(c["events"]) == 1
                    and pair[0] and previous == (pair, c["specimen_id"])
                ):
                    raise ValueError("Mixed specimen")
                if mode != c["mode"]:
                    # Live GUI Test plans can materialize the design in Live
                    # mode. Only the first device-side stage sets the run mode.
                    if not (
                        c["mode"] == "live" and mode == "test" and not design
                        and sid and sid == c["specimen_id"]
                        and "design" in c.get("evidence_at", {})
                        and all(e["operation"] == "design" for e in c["events"])
                    ):
                        raise ValueError("Mixed execution modes")
                    c["mode"] = c["source"] = mode
                event = {
                    k: _text(row.get(k))
                    for k in (
                        "operation",
                        "stage",
                        "status",
                        "at",
                        "station",
                        "reason",
                        "execution_id",
                    )
                }
                event["released"] = (
                    row.get("released") is True
                    and row["operation"] == "vision"
                    and row["status"] == "completed"
                )
                try:
                    facts = {}
                    if row["operation"] not in ("manipulation", "vision") or c.get("_virtual_sha256"):
                        facts = _evidence(run, row, idx, sid,
                                          input_sid=c["specimen_id"] if changing else None)
                except (OSError, TypeError, ValueError, KeyError, RecursionError):
                    facts = {}
                    incomplete = True
                if changing and not facts:
                    raise ValueError("Redesign output is not bound to its input")
                if sid:
                    c["specimen_id"] = sid
                if design and row["status"] != "running":
                    design_inputs.pop(idx, None)
                _fold(c, event, facts)
            except (OSError, TypeError, ValueError, KeyError, RecursionError):
                incomplete = True
    try:
        path, *_ = _file(run, "next_design/result.json", 2_000_000)
        result = _map(json.loads(path.read_bytes()))
        if (
            cycles
            and result.get("status") == "ready"
            and result.get("run_id") == rid
            and result.get("print_scheduled") is False
            and result.get("specimen_id")
        ):
            last = cycles[max(cycles)]
            if (
                last["specimen_id"] == result["specimen_id"]
                and last["events"]
                and all(r["operation"] == "design" for r in last["events"])
            ):
                last["preview"] = True
                last["training_point"] = result.get("used_as_training_point") is True
    except FileNotFoundError:
        pass
    except (OSError, ValueError, RecursionError):
        incomplete = True
    simulated_exports = set()
    for idx in sorted(cycles):
        c = cycles[idx]
        # A simulator can reuse the identical response for different designs.
        # Compare verified CSV receipts within this run, never preview pixels or rounded scores.
        digest = c.get("_virtual_sha256")
        if (digest and c["mode"] == "test" and c["source"] == "virtual"
                and c.get("curve") and "analysis" in c.get("evidence_at", {}) and not c["preview"]):
            if digest in simulated_exports:
                c["virtual_curve_reused"] = True
            simulated_exports.add(digest)
        _curve(run, c)
        _image(run, c)
        c.pop("_pending_simulation", None)
        c.pop("_virtual_sha256", None)
        c.pop("_observation", None)
        c.pop("_request", None)
        c.pop("_experiment", None)
        if c.get("raw_changed"):
            c.pop("search", None)
    return dict(
        run_id=rid,
        active=False,
        paused=False,
        incomplete=incomplete,
        cycles=[cycles[i] for i in sorted(cycles)],
    )


def _available(root):
    items = []
    for p in root.iterdir():
        if p.is_symlink() or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,191}", p.name):
            continue
        try:
            f = p / "workcell.jsonl"
            if f.is_file() and not f.is_symlink():
                items.append((f.stat().st_mtime_ns, p.name))
        except OSError:
            continue
    return [s for _, s in sorted(items, reverse=True)[:80]]


def install(app, services):
    @app.get("/api/virtual-lab/progress")
    def progress(run_id: str | None = Query(None, max_length=192)):
        controller = services.controller
        root = Path(controller._deps.run_root)
        state = controller._state
        stage = str(getattr(state.stage, "value", state.stage))
        current = state.run_id if stage not in ("idle", "complete") else None
        available = _available(root)
        rid = run_id or current or (available[0] if available else None)
        result = dict(run_id=rid, active=False, paused=False, incomplete=False, cycles=[])
        if rid:
            try:
                result = trace(root, rid)
            except (FileNotFoundError, ValueError, OSError) as exc:
                if rid != current:
                    raise HTTPException(404, "Run history is not available") from exc
            if rid == current and controller._state is state and state.run_id == rid:
                result.update(
                    active=True, paused=bool(state.is_paused), stage=stage, loop=state.loop_count
                )
        return JSONResponse(
            dict(result, available=available, current=current),
            headers={"Cache-Control": "no-store"},
        )


def rehearsal(root, rid, log):
    """Run only inside the disconnected router, after its existing boundary checks."""
    from experiments.disconnected_lab import trace as verified

    curves = {}

    def observe(row, receipt):
        if row["action"] == "qm100te.compression":
            sample = row["data"]["utm"]
            pts = list(zip(sample["displacement_mm"], sample["force_n"], strict=True))
            if not pts or any(not _number(v) for pair in pts for v in pair):
                raise ValueError("Missing rehearsal curve")
            curves[receipt] = pts

    snapshot = verified.read_trace(root, rid, log, on_receipt=observe)
    proof = verified.specimen_evidence(root, rid, log)
    if not snapshot or (rid, snapshot["specimen"], snapshot["cycle"], snapshot["digest"]) != (
        proof["run_id"],
        proof["specimen_id"],
        proof["cycle"],
        proof["route_digest"],
    ):
        raise ValueError("Rehearsal changed during read")
    operations = {
        "x2d.prepare": "specimen",
        "b601.transfer": "transfer",
        "cas.mass": "mass",
        "qm100te.compression": "measure",
    }
    statuses = {
        "Completed": "completed",
        "Waiting for mass": "waiting",
        "Awaiting approval": "waiting",
        "Outcome unconfirmed": "unknown",
        "Ready": "ready",
        "Next": "ready",
    }
    events = []
    for s in snapshot["stages"]:
        if s["status"] == "Pending":
            continue
        status = statuses[s["status"]]
        stamp = next(
            (
                e.get("timestamp")
                for e in reversed(snapshot["events"])
                if e["node"] == s["id"]
                and (e.get("event") == "lab.stage.completed") == (status == "completed")
            ),
            None,
        )
        events.append(
            dict(
                operation=operations[s["action"]],
                status=status,
                at=stamp,
                reason=_text(snapshot.get("reason")) if status == "waiting" else "",
            )
        )
    c = dict(
        loop=snapshot["cycle"],
        specimen_id=snapshot["specimen"],
        source="synthetic",
        mode="test",
        preview=False,
        events=events,
        released=False,
    )
    mass = proof.get("mass")
    if mass and mass["source"] == "synthetic_cas" and _number(mass.get("kg")):
        c["mass_g"] = mass["kg"] * 1000
    utm = proof.get("utm")
    if utm:
        if utm["source"] != "synthetic_qmesys_csv" or utm["receipt"] not in curves:
            raise ValueError("Unverified compression")
        pts = curves[utm["receipt"]]
        peak = max(pts, key=lambda p: p[1])
        indices = {0, len(pts) - 1, pts.index(peak)}
        indices.update(range(0, len(pts), math.ceil(len(pts) / 500)))
        c.update(
            curve=[list(pts[i]) for i in sorted(indices)],
            point_count=len(pts),
            curve_source="synthetic",
            metrics={"full_curve_peak_force_N": peak[1]},
        )
    return dict(
        run_id=rid,
        available=[rid],
        cycles=[c],
        active=snapshot["status"] != "complete",
        paused=snapshot["status"] in {"waiting_mass", "awaiting_approval"},
        incomplete=bool(snapshot.get("history_note")),
    )
