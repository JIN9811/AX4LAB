"""Compact, rebuildable projections of the Knowledge experiment ledger.

The ledger owns the evidence. Retrieval supplies historical context only. It never
adds observations to a campaign, changes the fixed design or authorizes a tool.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from knowledge.experiment_evidence import current_series, project_record, scope_key, series_key
from knowledge.stores import JsonlKnowledgeStore

_LOG = logging.getLogger(__name__)
_SCHEMA = "ax4lab.experiment_history.v1"


def _update(db, path):
    """Consume complete JSONL lines once, including pre-upgrade records."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS cursor_state (file TEXT, pos INTEGER, modified INTEGER, skipped INTEGER)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS observations (
        event TEXT PRIMARY KEY, cohort TEXT, scope TEXT, run TEXT, record TEXT,
        geometry TEXT, metric TEXT, origin TEXT, digest TEXT, eligible INTEGER,
        value REAL, variables TEXT, warnings TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS matched ON observations(cohort)")
    db.execute("CREATE INDEX IF NOT EXISTS raw_data ON observations(scope,digest)")
    if path is None:
        return 0
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        file_id = f"v3-{stat.st_dev}-{stat.st_ino}"
        old, pos, modified, skipped = db.execute("SELECT * FROM cursor_state").fetchone() or ("", 0, 0, 0)
        if (old, pos, modified) == (file_id, stat.st_size, stat.st_mtime_ns):
            return skipped
        if old != file_id or stat.st_size < pos or (stat.st_size == pos and stat.st_mtime_ns != modified):
            db.execute("DELETE FROM observations")
            pos = skipped = 0
        stream.seek(pos)
        while stream.tell() < stat.st_size:
            line = stream.readline()
            if not line.endswith(b"\n"):
                break
            pos = stream.tell()
            try:
                values = project_record(json.loads(line))
                db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError, sqlite3.ProgrammingError):
                skipped += 1
        db.execute("DELETE FROM cursor_state")
        db.execute("INSERT INTO cursor_state VALUES (?,?,?,?)", (file_id, pos, stat.st_mtime_ns, skipped))
    return skipped


def _open(root):
    ledger = Path(root) / JsonlKnowledgeStore.FILE_MAP["experiment_records"]
    db = sqlite3.connect(ledger.with_suffix(".index.sqlite3") if ledger.is_file() else ":memory:", timeout=1)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            skipped = _update(db, ledger if ledger.is_file() else None)
        return db, skipped
    except Exception:
        db.close()
        raise


def overview(root, run_id=None):
    """Public aggregate. Omit raw paths, notes, user scopes and specimen identifiers."""
    db, skipped = _open(root)
    where = "scope=?" + (" AND run=?" if run_id else "")
    args = (scope_key({}), run_id) if run_id else (scope_key({}),)
    with closing(db):
        by_source = dict(
            db.execute(f"SELECT origin, count(*) FROM observations WHERE {where} GROUP BY origin", args)
        )
        n, unique = db.execute(
            f"""SELECT count(NULLIF(digest,'')), count(DISTINCT NULLIF(digest,''))
                              FROM observations WHERE {where}""",
            args,
        ).fetchone()
        groups = db.execute(
            f"""SELECT geometry, metric, origin, count(*), count(DISTINCT NULLIF(digest,''))
                               FROM observations WHERE {where}
                               GROUP BY geometry, metric, origin ORDER BY count(*) DESC LIMIT 50""",
            args,
        )
        return {
            "schema": _SCHEMA,
            "total": sum(by_source.values()),
            "by_source": by_source,
            "with_raw_data": n,
            "distinct_raw_data": unique,
            "repeated_raw_data": n - unique,
            "skipped_rows": skipped,
            "groups": [
                dict(zip(("geometry", "metric", "origin", "records", "unique_inputs"), row)) for row in groups
            ],
        }


def _summarize(root, identity, run_id, *, include_current=False):
    db, _ = _open(root)
    args = [series_key(identity)]
    match = "cohort=?"
    # Older flat runs recorded no provider revision. Show their counts only,
    # never qualify such a record as measured evidence.
    if identity.get("domain") and not identity.get("module"):
        args.append(series_key({**identity, "domain": "", "package": "", "revision": ""}))
        match = "(cohort=? OR (cohort=? AND origin IN ('synthetic','unverified')))"
    if not include_current:
        match += " AND run<>?"
        args.append(run_id)
    with closing(db):
        counts = dict(
            db.execute(f"SELECT origin, count(*) FROM observations WHERE {match} GROUP BY origin", args)
        )
        if not counts:
            return {}
        n, unique = db.execute(
            f"""SELECT count(NULLIF(digest,'')), count(DISTINCT NULLIF(digest,''))
                               FROM observations WHERE {match}""",
            args,
        ).fetchone()
        tags = Counter()
        for (warnings,) in db.execute(
            f"SELECT warnings FROM observations WHERE {match} AND warnings!='[]'", args
        ):
            tags.update(json.loads(warnings))
        # Replayed files from other designs cannot be independent measurements.
        order = "ASC" if identity["direction"] == "minimize" else "DESC"
        accepted = f"""{match} AND eligible=1 AND NOT EXISTS
            (SELECT 1 FROM observations other WHERE other.scope=observations.scope
             AND other.digest=observations.digest AND other.event<>observations.event
             AND (other.origin<>'measured' OR other.variables<>observations.variables
                  OR other.cohort<>observations.cohort OR other.value<>observations.value))"""
        rows = db.execute(
            f"""WITH unique_files AS (
                SELECT record, run, value, variables, row_number() OVER (
                    PARTITION BY digest ORDER BY record,run) AS file_number
                FROM observations WHERE {accepted}
            ), trials AS (
                SELECT record,run,variables,avg(value) OVER setting AS mean_value,
                    min(value) OVER setting, max(value) OVER setting, count(*) OVER setting,
                    count(*) OVER (), row_number() OVER (PARTITION BY variables ORDER BY record,run) AS example
                FROM unique_files WHERE file_number=1 WINDOW setting AS (PARTITION BY variables)
            )
            SELECT * FROM trials WHERE example=1 ORDER BY mean_value {order}, record LIMIT 3""",
            args,
        ).fetchall()
        failures = db.execute(
            f"""SELECT record,variables,warnings FROM observations
            WHERE {match} AND origin='measured' AND eligible=0 AND warnings!='[]'
            ORDER BY rowid DESC LIMIT 3""",
            args,
        ).fetchall()
    return {
        "schema": _SCHEMA,
        "role": "historical_reference_only",
        "geometry": identity["geometry"],
        "metric": identity["metric"],
        "direction": identity["direction"],
        "unit": identity["unit"],
        "by_source": counts,
        "total": sum(counts.values()),
        "distinct_raw_data": unique,
        "repeated_raw_data": n - unique,
        "usable_measurements": rows[0][7] if rows else 0,
        "warning_counts": dict(tags.most_common(5)),
        "measured_issues": [
            {"record_id": rec, "parameters": json.loads(variables), "warnings": json.loads(warnings)}
            for rec, variables, warnings in failures
        ],
        "examples": [
            {
                "record_id": rec,
                "run_id": run,
                "value": avg,
                "min": low,
                "max": high,
                "replicates": count,
                "parameters": json.loads(variables),
            }
            for rec, run, variables, avg, low, high, count, _, _ in rows
        ],
    }


def history_for(state, ctx, *, spec=None, objective=None, root=None, evidence=None, include_current=False):
    """Use the installation's existing memory root, also in isolated tests and replays."""
    if root is None:
        memory = getattr(getattr(ctx, "paths", None), "memory_root", None)
        if memory is None:
            return {}
        root = Path(memory) / "knowledge"
    if not (Path(root) / JsonlKnowledgeStore.FILE_MAP["experiment_records"]).is_file():
        return {}
    try:
        if evidence:
            identity = evidence["identity"]
        else:
            spec = spec or state.current_experiment_spec
            identity = current_series(state, spec, objective)
        if not identity.get("geometry") or not identity.get("metric"):
            return {}
        return _summarize(root, identity, state.run_id, include_current=include_current)
    except (ValueError, TypeError, OSError, KeyError, AttributeError, sqlite3.Error):
        _LOG.warning("Experiment history unavailable for this decision", exc_info=True)
        return {}


def has_history(ctx):
    memory = getattr(getattr(ctx, "paths", None), "memory_root", None)
    return memory is not None and (Path(memory) / "knowledge" / JsonlKnowledgeStore.FILE_MAP["experiment_records"]).is_file()


def design_history(agent, state, ctx, prepared):
    """Prepare evidence before dispatch, so both native and local decisions see one snapshot."""
    if not has_history(ctx):
        return []
    constraints = prepared["constraints"]
    common = {
        **constraints,
        **state.current_experiment_spec,
        "printer_profile": agent._printer_profile(constraints),
    }
    for key in ("material", "layer_height_mm", "nozzle_diameter_mm"):
        common[key] = constraints.get(key)
    if not prepared.get("geometry_capability"):
        common.pop("geometry_request", None)
        common.update(agent._legacy_compat_fields(state.loop_count))
    objective = state.current_experiment_objective or prepared["objective"]
    seen, result = set(), []
    for candidate in sorted(prepared["ranked"], key=lambda c: c["candidate_id"]):
        spec = {**common, **candidate}
        series = (
            spec.get("geometry_type"),
            str(spec.get("specimen_size_mm")),
            str(spec.get("orientation_deg")),
            (spec.get("geometry_request") or {}).get("representation"),
        )
        if series in seen:
            continue
        seen.add(series)
        summary = history_for(state, ctx, spec=spec, objective=objective)
        if summary:
            result.append(summary)
    return result
