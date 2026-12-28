"""Continue observing published work, including after a Live server restart."""
import asyncio
from copy import copy
import json
import logging
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace

from app import printer_wait_recovery, saved_queue, saved_runs
from app.run_recovery import run_directory
from device_bridges.printer_fleet.dispatch import fresh_state
from experiments.transfer_mass import job_id
from orchestrator.state import Mode, Stage
from policies.guardian_condition import can_reobserve_print

log = logging.getLogger(__name__)


def _pointer(c):
    return Path(c._deps.run_root) / ".live-printer-watch.json"


def _job(state, spec, packet, ordinal):
    binding = packet.get("device_assignment") or {}
    action = binding.get("action") or {}
    specimen = spec.get("specimen_id")
    task = job_id(packet)
    if (not task or not specimen or packet.get("specimen_id") != specimen
            or not binding.get("revision") or not binding.get("resource")
            or not binding.get("printer_profile_id") or action.get("run_id") != state.run_id
            or action.get("specimen_id") != specimen or action.get("cycle") != ordinal - 1
            or not (packet.get("print_result") or {}).get("published")):
        raise ValueError("Missing confirmed printer binding")
    return dict(specimen_id=specimen, ordinal=ordinal, task_id=task, binding=binding,
                names=_names(spec, packet))


def _names(spec, packet):
    from app.control.printer_wait import PrinterCompletion
    return PrinterCompletion._expected_specimen_printer_job_names(spec, packet)


def _save(c, state, session, jobs, kind):
    run = run_directory(c._deps.run_root, state.run_id, exact_child=True)
    if kind == "queue":
        saved_queue.write(c, run, state, session)
    else:
        job, = jobs
        state.stage = Stage.SPECIMEN
        state.run_metadata["printer_wait_recovery"] = dict(
            status="ready", reason="server_restart", run_id=state.run_id, loop_id=state.loop_count,
            specimen_id=job["specimen_id"], task_id=job["task_id"], device_assignment=job["binding"])
        printer_wait_recovery.save_checkpoint(dict(state=state.model_dump(mode="json")),
            dict(session, state=dict(run_id=state.run_id)), run.parent, state.run_id)
    path = saved_runs.selection(run.parent, state.run_id)
    saved_runs.require(path.stem == kind)
    ticket = dict(run_id=state.run_id, kind=kind, version=saved_runs.digest(path))
    pointer = _pointer(c)
    with tempfile.NamedTemporaryFile(dir=pointer.parent, mode="w", delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(ticket, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(pointer)
        finally:
            tmp.unlink(missing_ok=True)
    return dict(ticket, jobs=jobs)


async def arm(c, *, pending=None, specimen=None):
    """Write once per change in the set of waiting printers, never once per poll."""
    state = c._state
    if (not getattr(c, "_planning_session_id", None) or getattr(state, "mode", None) != Mode.LIVE
            or state.is_paused or c._active_safety_sources()
            or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
        return
    try:
        if pending is not None:
            if not pending or any(row["status"] != "printing" for row in pending):
                return
            jobs = [_job(state, row["spec"], row["packet"], row["n"]) for row in pending]
            kind = "queue"
        else:
            if specimen.get("existing_specimen") or state.run_metadata.get("specimen_pipeline"):
                return
            jobs = [_job(state, state.current_experiment_spec, specimen, state.loop_count+1)]
            kind = "printer_wait"
        previous = getattr(c, "_armed_print", None)
        if (previous and not previous.get("withdrawn") and previous["run_id"] == state.run_id
                and previous["jobs"] == jobs):
            return
        session = dict(planning_session_id=c._planning_session_id,
                       transcript_path=str(c._planning_transcript_path()))
        frozen = state.model_copy(deep=True, update={"is_paused": True})
        frozen.run_metadata["_restart_printers"] = jobs
        if specimen is not None:
            frozen.run_metadata["specimen_result"] = specimen
        c._armed_print = await asyncio.to_thread(_save, c, frozen, session, jobs, kind)
        if (c._state is not state or state.is_paused or state.stop_requested or state.safe_stop_requested
                or state.emergency_stop_requested):
            retire(c)
    except saved_runs.ERRORS as exc:
        # An optional checkpoint failure must not interrupt fabrication.
        log.warning("Printer watch snapshot unavailable for %s (%s)", state.run_id, type(exc).__name__)


def withdraw(c):
    """A pause or stop cancels automatic reattachment, preserving the manual checkpoint."""
    ticket = getattr(c, "_armed_print", None)
    if not ticket:
        return
    try:
        pointer = _pointer(c)
        if pointer.is_file() and json.loads(pointer.read_text()).get("version") == ticket["version"]:
            pointer.unlink()
    except saved_runs.ERRORS:
        log.info("Printer watch superseded for %s", ticket["run_id"])
    ticket["withdrawn"] = True
    c._printer_restart = None


def retire(c):
    """Retire only our own snapshot. A later manual save always wins."""
    ticket = getattr(c, "_armed_print", None)
    if not ticket or getattr(c, "_closing_print_observer", False):
        return
    withdraw(c)
    c._armed_print = None
    try:
        path = saved_runs.selection(c._deps.run_root, ticket["run_id"])
        if saved_runs.digest(path) == ticket["version"]:
            path.unlink()
    except saved_runs.ERRORS:
        log.info("Printer watch superseded for %s", ticket["run_id"])


def matches(status, binding, task, classified):
    return (fresh_state(status, SimpleNamespace(profile_id=binding["printer_profile_id"]))
            and classified.get("task_id") == task and classified.get("job_matches_current") is True
            and classified.get("status") in {"running", "complete"})


def retry_delay(c, packet, spec, task, attempt):
    """Only a communication gap on the still-owned job is eligible for backoff."""
    owner = getattr(c, "_printer_watch_owner", c)
    state = owner._state
    if (not task or getattr(state, "mode", None) != Mode.LIVE
            or state.run_id != c._state.run_id or state.is_paused or state.stop_requested
            or state.safe_stop_requested or state.emergency_stop_requested or owner._active_safety_sources()):
        return None
    row = dict(packet=packet, spec=spec, n=c._state.loop_count+1)
    record = dict(status="ready", reason="printer_observation_lost", run_id=state.run_id,
                  task_id=task, specimen_id=spec["specimen_id"], loop_id=row["n"]-1)
    if can_reobserve_print(state, record, row):
        return min(30, 2 ** min(attempt, 5))


async def _observe(c, job):
    binding = job["binding"]
    result = dict(printer=binding["printer_profile_id"], task_id=job["task_id"],
                  specimen_id=job["specimen_id"], ordinal=job["ordinal"])
    watcher = copy(c)
    watcher._state = c._state.model_copy(update={"run_metadata": {"specimen_result": {"device_assignment": binding}}})
    try:
        status = await watcher._read_specimen_printer_completion_status()
        fields = c._classify_specimen_printer_completion_status(
            status, started_seen=True, expected_job_names=tuple(job["names"]))
        profile = (status.get("selected_printer") or {}).get("profile_id")
        if profile and profile != result["printer"]:
            return dict(result, status="review_required")
        if matches(status, binding, job["task_id"], fields):
            return dict(result, status=fields["status"], progress_percent=fields["progress_percent"])
        if fields["status"] != "transient" and fresh_state(status, SimpleNamespace(profile_id=result["printer"])):
            return dict(result, status="review_required")
    except ValueError:
        return dict(result, status="review_required")
    except (OSError, RuntimeError):
        pass
    return dict(result, status="reconnecting")


async def recover(c):
    """Only a pointer captured at startup may reattach. Never scan or replay older runs."""
    pointer = _pointer(c)
    if not pointer.is_file() or pointer.is_symlink():
        return
    ticket = json.loads(pointer.read_text())
    rid = ticket["run_id"]
    original = c._state
    if original.stage != Stage.IDLE or original.is_paused or not saved_runs.idle(c):
        return
    snapshot, kind, version, _ = await asyncio.to_thread(saved_runs.read, c, rid)
    if (kind not in {"queue", "printer_wait"} or ticket["kind"] != kind or ticket["version"] != version
            or not snapshot.is_paused or snapshot.mode != Mode.LIVE):
        return
    jobs = snapshot.run_metadata["_restart_printers"]
    restored = None
    while True:
        if (c._state is not (restored or original) or not saved_runs.idle(c)
                or (not restored and (original.stage != Stage.IDLE or original.is_paused))
                or (restored and not restored.is_paused) or c._error_resume_lock.locked()):
            return
        rows = await asyncio.gather(*(_observe(c, job) for job in jobs))
        if (c._state is not (restored or original) or not saved_runs.idle(c)
                or (restored is not None and not restored.is_paused)
                or not pointer.is_file() or json.loads(pointer.read_text()) != ticket):
            return
        states = {r["status"] for r in rows}
        if not states or "review_required" in states:
            status = "review_required"
        elif "reconnecting" in states:
            status = "reconnecting"
        else:
            if not restored:
                async with c._error_resume_lock:
                    if c._state is not original:
                        return
                    await saved_runs.restore(c, rid, ticket["version"])
                    restored = c._state
                    restored.run_metadata.pop("_restart_printers", None)
                    c._armed_print = dict(ticket, jobs=jobs)
            status = "complete" if states == {"complete"} else "observing"
        c._printer_restart = dict(run_id=rid, status=status, printers=rows,
                                  checked_at=time.time(), restored=bool(restored))
        if status in {"complete", "review_required"}:
            return
        await asyncio.sleep(10)


def report_connection(c, assignment, task, attempt, status):
    owner = getattr(c, "_printer_watch_owner", c)
    if owner._state.run_id == c._state.run_id:
        owner._state.run_metadata.setdefault("printer_connections", {})[assignment["printer_profile_id"]] = dict(
            status=status, task_id=task, retries=attempt, checked_at=time.time())


async def on_startup(c):
    c._closing_print_observer = False
    try:
        await recover(c)
    except saved_runs.ERRORS as exc:
        c._printer_restart = dict(status="review_required", checked_at=time.time(), restored=False)
        log.info("Printer watch requires review (%s)", type(exc).__name__)


def status(c):
    meta = c._state.run_metadata
    restart = getattr(c, "_printer_restart", None)
    if restart and ((restart["restored"] and (c._state.run_id != restart["run_id"] or not c._state.is_paused))
                    or (not restart["restored"] and c._state.stage != Stage.IDLE)):
        restart = None
    robots = {}
    for key in ("mtc_execution", "mtc_clear_execution"):
        record = meta.get(key) or {}
        if record.get("observation_recovery"):
            robots[key] = record["observation_recovery"]
    calibration = {}
    if (schedule := meta.get("workcell_schedule") or {}).get("run_id") == c._state.run_id:
        calibration["printers"] = schedule.get("printer_calibration", {})
    mass = meta.get("transfer_mass") or {}
    if "tare_offset_g" in mass and (mass.get("identity") or {}).get("run_id") == c._state.run_id:
        calibration["scale"] = {k: mass[k] for k in ("tare_offset_g", "gross_g", "mass_g")}
    if zero := meta.get("qm_load_zero"):
        calibration["utm"] = {k: zero[k] for k in ("test_no", "offset_kgf", "calibrated_at",
            "raw_load_kgf", "load_above_zero_kgf", "sampled_at") if k in zero}
    ticket = getattr(c, "_armed_print", None)
    observing = bool(ticket and not ticket.get("withdrawn") and ticket["run_id"] == c._state.run_id
                     and (not restart or restart["status"] in {"observing", "reconnecting"}))
    return dict(run_id=c._state.run_id, restart=restart, connections=meta.get("printer_connections", {}),
                robots=robots, calibration=calibration, observing=observing,
                workcell=saved_runs._latest_wait(c))
