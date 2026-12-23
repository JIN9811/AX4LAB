"""End workcell leases at run boundaries. No motion, redispatch or clearance receipts."""
from __future__ import annotations

import asyncio
from contextlib import closing
import hashlib
import json
import logging
import re
import sqlite3

from app.run_recovery import run_directory
from experiments.workcell import Workcell
from orchestrator.state import Mode, Stage

log = logging.getLogger(__name__)
WAITING = {"waiting", "pending", "reviewing", "running", "retrying", "waiting_for_input"}
FINAL = {"failed", "exhausted", "unrecoverable"}


def cell_for(controller):
    return Workcell(controller._deps.agent_context.paths.memory_root)


def _current(state, record):
    return (isinstance(record, dict) and record.get("run_id", state.run_id) == state.run_id
            and record.get("experiment_id", state.experiment_id) == state.experiment_id
            and record.get("loop_id", record.get("cycle", state.loop_count)) == state.loop_count
            and record.get("specimen_id", state.current_experiment_spec.get("specimen_id"))
            == state.current_experiment_spec.get("specimen_id"))


def terminal_reason(controller, *, failed=False):
    """A failed attempt, a pause and an exhausted recovery are different boundaries."""
    from app import saved_runs
    from app.equipment_entry_resume import stopped_matches
    from app.specimen_resume import current_failure
    from app.resume_routing import ROUTES
    state = controller._state
    meta = state.run_metadata
    wait = meta.get("guardian_recovery_wait") or {}
    # Guardian accounts for a completed review before returning a terminal stop.
    # The global count can already point at the next cycle. A normal cycle-budget
    # completion clears planning_tail_halted and remains on the verified finish path.
    halted = state.stage == Stage.COMPLETE and meta.get("planning_tail_halted") is True
    boundary = (_current(state, wait) or
                (halted and _current(state, dict(wait, loop_id=state.loop_count))
                 and wait.get("loop_id") == state.loop_count - 1))
    reason = wait.get("status") if boundary else None
    fatal = meta.get("latest_terminal_error") or {}
    exhausted = (fatal.get("run_id") == state.run_id
                 and fatal.get("category") == "retry_exhausted_agent_exception")
    if (state.safe_stop_requested or reason in WAITING or meta.get("pending_specimen_input")
            or meta.get("approval_blocked_stage") or stopped_matches(state)
            or any(item.get("status") == "pending" for item in (meta.get("runtime_approvals") or {}).values())):
        return None
    if not exhausted and (state.emergency_stop_requested or meta.get("active_safety_sources")):
        return None
    keys = {"specimen_retry", *(key for key, *_ in ROUTES)}
    retries = [meta[key] for key in keys if key in meta and _current(state, meta[key])]
    if any(item.get("status") in WAITING | {"ready", "retry_prepared"} for item in retries):
        return None
    # A preparation marker can survive an exception thrown by the retry itself.
    entry = meta.get("equipment_entry_recovery") or {}
    failed_retry = state.stage == Stage.ERROR and (
        (failed and reason == "retry_prepared" and _current(state, entry)
         and entry.get("status") == "running" and entry.get("recovery_id")) or any(
            item.get("status") == "needs_attention"
            and (item.get("error") or (item.get("result") or {}).get("decision") == "error")
            for item in retries))
    final = exhausted or reason in FINAL or failed_retry or any(item.get("status") in FINAL for item in retries)
    if reason == "retry_prepared" and not final:
        return None
    if (state.is_paused or current_failure(state)) and not final:
        return None
    stopped = state.stop_requested or halted or (state.stage == Stage.COMPLETE and reason == "stopped")
    if not (final or failed or state.stage == Stage.ERROR or stopped):
        return None
    # Capture happens first. A restorable checkpoint still owns its resources.
    try:
        saved_runs.selection(controller._deps.run_root, state.run_id)
    except (FileNotFoundError, ValueError):
        pass
    else:
        return None
    return "stopped" if stopped and not (final or failed) else "failed"


def _binding(state):
    m = state.run_metadata
    row = m.get("workcell") or {}
    packet = dict(experiment_id=state.experiment_id)
    for operation, key in (("transfer", "mtc_execution"), ("remove", "mtc_clear_execution")):
        job = m.get(key) or {}
        receipt = job.get("receipt") or {}
        research = receipt.get("research") or {}
        if (not job.get("robot_run_id") or job["robot_run_id"] != receipt.get("id")
                or receipt.get("execution_target") != "physical" or receipt.get("plan_only") is not False
                or research.get("run_id") != state.run_id or research.get("experiment_id") != state.experiment_id):
            continue
        action = m.get("utm_clear_execution" if operation == "remove" else "manipulation_result") or {}
        same_job = operation == "remove" or action.get("robot_run_id", action.get("id")) == receipt["id"]
        packet[operation] = dict(job=receipt["id"], task_id=receipt["task_id"], revision=receipt["revision"],
                                 research=research, xml_sha256=receipt.get("xml_sha256"),
                                 step_id=row.get("id") if row.get("operation") == operation else None,
                                 session=action.get("session_id") if same_job else None)
    return packet


def finish(controller, *, abandoned=False, failed=False):
    """Called only after the owning task has ended or an explicit reset cancelled it."""
    state = controller._state
    if state.mode != Mode.LIVE or state.stage == Stage.IDLE:
        return
    try:
        reason = "abandoned" if abandoned else terminal_reason(controller, failed=failed)
        if not reason:
            return
        cell = cell_for(controller)
        if not cell.path.exists():
            return
        cell.request_close(state.run_id, reason, _binding(state))
        # The observer handles any outstanding physical responses after restart, too.
        cell.close_if_idle(state.run_id)
    except Exception:
        log.exception("Workcell close deferred for %s", state.run_id)


def _snapshot(cell):
    """Do not pollute the database with an empty transaction on each observation."""
    if not cell.path.is_file():
        return {}, set()
    with closing(sqlite3.connect(cell.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "cell_owners" not in tables:
            return {}, set()
        owners = {}
        for row in db.execute("SELECT DISTINCT owner FROM cell_owners WHERE owner LIKE '[%'"):
            key = row[0]
            identity = json.loads(key)
            if isinstance(identity, list) and len(identity) == 3:
                owners[key] = cell._steps(db, key) if "cell_steps" in tables else []
        active = {json.loads(key)[0] for key in owners}
        return owners, active


def _archived(controller, cell, rid):
    """Import explicit prior abandonments only. Folder age or absence is never an end signal."""
    from orchestrator.state import OrchestratorState
    root = run_directory(controller._deps.run_root, rid, exact_child=True)
    folder = root / "archive/abandoned"
    path = folder / "disposition.json"
    if not path.is_file() or path.resolve() != path or (root / "recovery").exists():
        return
    doc = json.loads(path.read_bytes())
    if (doc.get("run_id") != rid or doc.get("disposition") != "abandoned"
            or doc.get("recovery_archive") != "archive/abandoned/recovery"):
        return
    for checkpoint in (folder / "recovery").glob("*.json"):
        if checkpoint.resolve() != checkpoint:
            continue
        raw = checkpoint.read_bytes()
        if hashlib.sha256(raw).hexdigest() != doc.get("held_checkpoint"):
            continue
        state = OrchestratorState.model_validate(json.loads(raw)["body"]["snapshot"]["state"])
        ticket = state.run_metadata.get("workcell") or {}
        if (state.run_id == rid and state.mode == Mode.LIVE and ticket.get("run_id") == rid
                and ticket.get("id") and ticket["id"] == doc["last_progress"]["step_id"]
                and ticket["specimen_id"] == state.current_experiment_spec["specimen_id"] == doc["specimen"]):
            cell.request_close(rid, "abandoned", _binding(state))
        return


async def _robot(binding, owner, step):
    from device_bridges.lerobot.saved_runs import _request
    command = binding.get(step["operation"]) or {}
    rid, loop, specimen = json.loads(owner)
    job = command.get("job", "")
    research = command.get("research") or {}
    if (not re.fullmatch("[a-zA-Z0-9_-]{1,128}", job)
            or research.get("run_id") != rid or research.get("specimen_id") != specimen
            or research.get("experiment_id") != binding["experiment_id"]
            or research.get("loop_id") != f"loop-{loop}" or research.get("target") != "physical"
            or (command.get("step_id") is not None and command["step_id"] != step["id"])
            or (command.get("session") and command["session"] != step["session"])):
        return None
    if not command.get("step_id") and not command.get("session"):
        return None
    if step["operation"] == "remove" and not command.get("session"):
        return None
    job_status = await _request("GET", "/runs/" + job, "physical")
    if (job_status.get("status") not in {"SUCCEEDED", "FAILED", "CANCELED", "CANCELLED"}
            or not job_status.get("finished_at") or job_status.get("id") != job
            or job_status.get("plan_only") is not False or job_status.get("mode") != "planning"
            or any(job_status.get(k) != command[k] for k in ("research","task_id","revision","xml_sha256"))):
        return None
    status = await _request("GET", "/status", "physical")
    backend = status["backend"]
    if (status.get("active_run") or backend.get("busy") is not False or backend.get("connected") is not True
            or backend.get("mode") != "planning" or backend.get("environment") != "physical"
            or backend.get("attachment")):
        return None
    return dict(source="robot", id=job, status=job_status["status"], finished=job_status["finished_at"])


async def _unstarted_removal(controller, cell, binding, owner, step):
    """A closed reservation can be released even if no robot job ID was issued."""
    from app import platen_return
    from device_bridges.lerobot.saved_runs import _request
    pair = await asyncio.to_thread(platen_return.declined_close, controller._deps.run_root,
                                   cell.path.parent, owner, step, binding)
    if not pair:
        return None
    state, proof = pair
    receipt = await platen_return.return_receipt(state, proof)
    status = await _request("GET", "/status", "physical")
    backend = status["backend"]
    if (status.get("active_run") or backend.get("busy") is not False or backend.get("connected") is not True
            or backend.get("mode") != "planning" or backend.get("environment") != "physical"
            or backend.get("attachment") or backend.get("unresolved")):
        return None
    return dict(source="robot", status="REFUSED", not_dispatched=True, receipt=receipt,
                transfer_id=proof["transfer_id"], task_id=proof["task"]["task_id"])


def _equipment(cell, owner, step):
    from utils.equipment_runtime_service import EquipmentRuntimeService
    rid, _, specimen = json.loads(owner)
    root = cell.path.parent / "equipment_runtime"
    if not step["session"]:
        return None
    physical = workflow = None
    for folder in (root / "workflow_decisions", root):
        store = EquipmentRuntimeService(folder)
        if not (folder / "executions").exists():
            continue
        latest = store.latest(run_id=rid)
        if not latest:
            continue
        if (latest["identity"]["specimen_id"] != specimen
                or latest["lifecycle"] not in ("COMPLETED","ABORTED","BLOCKED")):
            return None
        if folder == root:
            physical = latest
        elif latest["execution_id"] != step["session"]:
            return None
        else:
            workflow = latest
    if (physical and physical["mode"] == "live"
            and (workflow or physical["execution_id"] == step["session"])):
        return dict(source="equipment", id=physical["execution_id"], status=physical["lifecycle"])
    return None


def _ended_printers(controller, cell, rid):
    """Refresh only an already dispatched, still-active job against its pinned printer."""
    from device_bridges.printer_fleet.dispatch import fresh_state
    with closing(sqlite3.connect(cell.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        jobs = cell._printer_actions(db, rid)
    for job in jobs:
        if job["status"] != "active" or not job["task_id"]:
            continue
        manager = controller._bound_printer(dict(printer_profile_id=job["profile_id"],
                                                 resource=job["resource"], revision=job["revision"]))
        profile = manager.fleet_selection()[0]
        if profile.profile_id != job["profile_id"] or profile.station != job["station"]:
            continue
        observation = manager.prepare(dict(runtime_mode="live", health_only=True, status_only=True,
                                           skip_ftps_probe=True, force_mqtt_refresh=True))
        if (fresh_state(observation, profile) and not observation["mqtt_snapshot"].get("retained")
                and str(observation.get("observed_job_id")) == job["task_id"]
                and observation.get("observed_job_state") in {"FINISH", "FINISHED", "COMPLETED", "CANCELLED", "CANCELED", "ABORTED"}):
            fields = ("run_id", "cycle", "specimen_id", "stage", "operation", "attempt")
            action = dict(zip(fields, json.loads(job["action"]), strict=True))
            cell.reconcile(dict(action, digest=job["digest"]), dict(resource=job["resource"],
                           task_id=job["task_id"], terminal=True, cleared=False))


async def reconcile(controller):
    """Recheck pending closures on the existing observer cadence, with no time-based unlock."""
    cell = cell_for(controller)
    owners, active = await asyncio.to_thread(_snapshot, cell)
    if active:
        known = await asyncio.to_thread(cell.closures)
        for rid in active.difference(known):
            if rid != controller._state.run_id:
                try:
                    await asyncio.to_thread(_archived, controller, cell, rid)
                except (OSError, ValueError, TypeError, KeyError):
                    log.warning("Cannot verify the archived disposition of %s", rid)
    pending = await asyncio.to_thread(cell.closures, pending=True)
    for rid, binding in pending.items():
        try:
            await asyncio.to_thread(_ended_printers, controller, cell, rid)
            confirmations = {}
            for owner, steps in owners.items():
                if json.loads(owner)[0] != rid:
                    continue
                for step in steps:
                    if not step["ended"] or step["status"] not in ("unknown", "waiting"):
                        continue
                    if step["operation"] == "measure":
                        proof = await asyncio.to_thread(_equipment, cell, owner, step)
                    elif step["operation"] == "remove" and step["status"] == "unknown" and not binding.get("remove"):
                        proof = await asyncio.wait_for(
                            _unstarted_removal(controller, cell, binding, owner, step), timeout=5)
                    else:
                        proof = await asyncio.wait_for(_robot(binding, owner, step), timeout=5)
                    if proof:
                        confirmations[step["id"]] = dict(owner=owner, step=step, terminal=proof)
            outcome = await asyncio.to_thread(cell.close_if_idle, rid, confirmations)
            if outcome:
                log.info("Closed %s workcell leases after %s, run %s", len(outcome["resources"]), outcome["reason"], rid)
        except Exception:
            log.exception("Terminal owner check failed for %s. Will retry.", rid)
