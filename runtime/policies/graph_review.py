"""Provenance of a graph check, independent of sensor and specimen quality."""
from __future__ import annotations

from orchestrator.approval_binding import fingerprint

UNVERIFIED = "GRAPH_REVIEW_UNVERIFIED"
LEGACY_MESSAGE = "live dry-run evidence is not attached to runtime_graph metadata"
NOTICE = "No matching graph check is recorded for the selected graph and module versions."


def reviewed_program(graph, modules, lookup):
    """Keep only evidence for the run's frozen graph and effective modules.

    The IDE lookup checks the current source-file revisions. The normalized
    snapshot check also covers a module edit during or after admission.
    """
    if lookup is None:
        return {}
    current, record = lookup(graph)
    if (not current or not record or record.get("live_gate_recorded") is not True
            or record.get("graph_id") != graph.id or not record.get("dry_run_at")
            or record.get("digest") != fingerprint(graph.model_dump(mode="json"))
            or record.get("module_snapshot_hash") != fingerprint(modules)):
        return {}
    return {key: record[key] for key in ("graph_id", "digest", "module_snapshot_hash", "dry_run_at")}


def notice_key(gate):
    """Coalesce only repetitions of this single, non-blocking program notice."""
    alarms = gate.get("alarms")
    if (gate.get("stage") != "runtime" or gate.get("phase") != "pre_run"
            or gate.get("decision") != "allow_with_warning" or not isinstance(alarms, list)
            or len(alarms) != 1 or not isinstance(alarms[0], dict)):
        return None
    alarm = alarms[0]
    if (alarm.get("severity") != "warning" or alarm.get("source_path") != "payload.warnings"
            or (alarm.get("reason_code"), alarm.get("message")) not in {
                (UNVERIFIED, NOTICE), (UNVERIFIED, LEGACY_MESSAGE), ("DATA_QUALITY_LOW", LEGACY_MESSAGE)}):
        return None
    return gate.get("run_id"), gate.get("experiment_id"), gate.get("loop_id")


def note_occurrence(summary, gate):
    """Show the latest recurrence and keep earlier version coverage explicit."""
    summary["gate_id"] = gate.get("gate_id", "")
    summary["occurrences"] += 1
    program = (gate.get("audit_log") or {}).get("graph_program_hash")
    if not program:
        summary["unversioned"] += 1
    elif program not in summary["program_hashes"]:
        summary["program_hashes"].append(program)
