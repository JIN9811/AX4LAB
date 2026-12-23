"""Receipt counts for the Guardian display. No authority over tool execution."""

from __future__ import annotations

from experiments.transfer_mass import job_id

_STARTS = ("robot.pick_place", "lerobot.rollout.start", "lerobot.rollout_start")


def _obj(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _live(mode):
    return str(getattr(mode, "value", mode)).lower() == "live"


def successful_start(record, rid):
    if (
        record.get("tool") in _STARTS
        and record.get("status") == "completed"
        and record.get("result_ok") is True
        and not record.get("failure_code")
        and record.get("run_id") == rid
        and rid
        and isinstance(record.get("call_id"), str)
    ):
        return record["call_id"].strip()
    return ""


def remember_rollout(state, record):
    """Retain accepted start IDs before the rotating call window fills up with polls."""
    if record.get("tool") not in _STARTS or not _live(getattr(state, "mode", None)):
        return
    rid = getattr(state, "run_id", None)
    key = successful_start(record, rid)
    if not key:
        return
    meta = state.run_metadata
    receipt = _obj(meta.get("guardian_rollout_starts"))
    if receipt.get("run_id") != rid or not isinstance(receipt.get("ids"), list):
        receipt = meta["guardian_rollout_starts"] = {"run_id": rid, "ids": []}
    if key not in receipt["ids"]:
        receipt["ids"].append(key)


def printed_job(packet):
    """A job number for a bed-only command does not describe a print."""
    packet = _obj(packet)
    result = _obj(packet.get("print_result"))
    if (
        result.get("published") is not True
        or packet.get("existing_specimen")
        or result.get("existing_specimen")
        or result.get("print_body_skipped")
        or packet.get("printer_mode") not in (None, "live")
        or packet.get("dry_run")
        or result.get("dry_run")
        or not isinstance(result.get("post_publish_status", {}), dict)
    ):
        return ""
    return job_id(packet)


def observed(state):
    counts = dict(physical_prints=0, robot_live_rollouts=0)
    if not _live(state.get("mode")):
        return counts
    meta = _obj(state.get("run_metadata"))
    rid = state.get("run_id")
    starts = _obj(meta.get("guardian_rollout_starts"))
    ids = {
        k
        for k in _list(starts.get("ids"))
        if k and isinstance(k, str) and starts.get("run_id") == rid
    }
    for row in _list(meta.get("tool_call_records")):
        key = successful_start(_obj(row), rid)
        if key:
            ids.add(key)
    counts["robot_live_rollouts"] = len(ids)
    queue = _obj(meta.get("specimen_pipeline"))
    jobs = set()
    for row in _list(queue.get("items")):
        row = _obj(row)
        if row.get("print_dispatched") is True and row.get("print_job_id") and row.get("printer"):
            jobs.add((str(row["printer"]), str(row["print_job_id"])))
    packet = _obj(meta.get("specimen_result"))
    # The durable queue owns all published jobs in a scheduled series. Do not
    # count the same job again just because it is the current specimen.
    if queue.get("items") is None and packet.get("run_id") == rid and rid and printed_job(packet):
        counts["physical_prints"] = 1
    else:
        counts["physical_prints"] = len(jobs)
    return counts
