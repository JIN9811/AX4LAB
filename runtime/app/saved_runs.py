"""Operator-selected, non-actuating restoration using each stage's recovery owner."""
import asyncio
import importlib
import logging
import os
from pathlib import Path
import sqlite3
import stat

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from app.device_selection import local
from app.printer_wait_recovery import digest, install_session
from app.run_recovery import run_directory
from orchestrator.state import Mode, OrchestratorState, Stage

# Forward order of a single physical session. Never choose by mtime or fall
# back to an earlier step when a later step has been claimed or damaged.
STEPS = {
    "rs_preparation": "Before printer · RS preparation",
    "printer_wait": "Printer completion",
    "scene_review": "Pickup observation",
    "return_review": "Empty return",
    "terminal_review": "Transfer result",
    "equipment_selection": "Equipment selection",
    "compression": "Before compression",
    "compression_observation": "Placement image",
    "qm_pointer": "Test program review",
    "qm_collection": "Raw data collection",
    "qm_result": "Compression result",
    "qm_disposal": "Specimen disposal",
    "platen_return": "UTM pickup held · verify return",
    "qm_analysis": "Compression analysis",
    "qm_knowledge": "Knowledge handoff",
    "qm_bo": "BO handoff",
}
LABELS = dict(STEPS, queue="Specimen queue", checkpoint="Equipment result", results="Final results")
MODULES = dict(terminal_review="terminal_review", compression="compression_recovery",
               compression_observation="compression_observation", qm_pointer="qm_pointer_review",
               qm_collection="qm_collection_review", qm_result="qm_result_review", qm_disposal="qm_disposal", platen_return="platen_return",
               qm_analysis="qm_analysis", qm_knowledge="qm_knowledge", qm_bo="qm_bo")
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError, sqlite3.Error)
logger = logging.getLogger(__name__)


def require(ok):
    if not ok:
        raise ValueError("Checkpoint or controller changed. Refresh Saved runs.")


def checkpoint_kind(path):
    return "return_review" if path.stem.startswith("return_review-") else path.stem


def selection(root, rid):
    folder = run_directory(root, rid, exact_child=True) / "recovery"
    require(not folder.is_symlink())
    names = set(os.listdir(folder))
    if "results.json" in names:
        from app.result_continuation import available
        path = folder / "results.json"
        require("queue.json" not in names and "bo_budget_checkpoint.json" not in names and available(path))
        return path
    # A removed result cursor must not expose an older physical checkpoint.
    require(not any(k.startswith("results-") and k.endswith(".claim") for k in names))
    present = [k for k in STEPS if k+".json" in names or k+".claim" in names]
    if "rs_preparation.claim" in names:
        present.remove("rs_preparation")  # consumed before any later checkpoint, including equipment
    kinds = present[-1:] + [k for k in ("checkpoint", "queue") if k+".json" in names]
    require(len(kinds) == 1 and "bo_budget_checkpoint.json" not in names)
    kind, = kinds
    path = folder / (kind+".json")
    if kind == "return_review" and "return_review.claim" in names:
        from app.observation_history import pending
        path = pending(folder)
    require(path.with_suffix(".claim").name not in names and not path.is_symlink() and path.is_file()
            and stat.S_IMODE(path.stat().st_mode) == 0o600)
    return path



def progress(run, *, legacy=False):
    """Use the receipt log for older runs. A running row is not a completion."""
    import json
    cursor = run / "runtime/live-progress.json"
    log = run / "workcell.jsonl"
    if (run.is_symlink() or (run / "runtime").is_symlink() or cursor.is_symlink()
            or log.is_symlink() or not log.is_file() or not (legacy or cursor.is_file())):
        return None
    try:
        if cursor.exists():
            doc = json.loads(cursor.read_bytes())
            require(doc["schema"] == "live_progress.v1" and doc["run_id"] == run.name)
        else:
            doc = {}
        tail = None
        completed = None
        partial = False
        with log.open("rb") as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    if not line.endswith(b"\n") and doc and tail:
                        partial = True
                        break
                    raise
                require(event["mode"] == "live" and event["run_id"] == run.name)
                scope = (event["loop_id"],event["specimen_id"])
                if tail and scope != (tail["loop_id"],tail["specimen_id"]):
                    completed = None
                if event["status"] == "completed":
                    completed = event["operation"]
                tail = event
        if not tail:
            return None
        if doc and any(doc["step"].get(k) != tail.get(k) for k in ("id","status","loop_id","specimen_id","operation")):
            # The process may have died between flushing the receipt and replacing the cursor.
            doc = {}
        return dict(phase=doc.get("phase","receipt"), stage=doc.get("stage",tail["stage"]),
                    operation=tail["operation"], status="unknown" if partial else tail["status"],
                    step_id=tail["id"], partial_tail=partial,
                    last_completed=completed, loop_id=tail["loop_id"], specimen_id=tail["specimen_id"],
                    total_cycles=doc.get("total_cycles"),test_no=doc.get("test_no"),
                    saved=max(log.stat().st_mtime,cursor.stat().st_mtime if cursor.is_file() else 0))
    except ERRORS:
        return None



def reconcile_progress(c, run, *, legacy=False):
    """One interrupted work item can have a newer durable device receipt."""
    from contextlib import closing
    import json
    from experiments.workcell import Workcell
    item = progress(run, legacy=legacy)
    if not item or item.get("partial_tail") or item["operation"] not in {"transfer", "measure", "remove"}:
        return item
    try:
        path = Workcell(c._deps.agent_context.paths.memory_root).path
        if not path.is_file() or path.is_symlink():
            return item
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.3)) as db:
            row = db.execute("SELECT owner,operation,status,ended FROM cell_steps WHERE id=?",
                             (item["step_id"],)).fetchone()
        if (not row or json.loads(row[0]) != [run.name, item["loop_id"], item["specimen_id"]]
                or row[1] != item["operation"]):
            return item
        item["workcell_status"] = row[2]
        if row[2] == "completed" and row[3] and item["status"] in {"running","unknown","waiting"}:
            item["last_completed"] = item["operation"]
            item["reconciled"] = True
    except ERRORS:
        pass
    return item


def interrupted(c, run):
    """Unclaimed recovery views may inspect progress, never replay an earlier stage."""
    info = reconcile_progress(c,run)
    if (not info or info["stage"] in {"idle","complete"} or info["phase"] == "stopped"
            or (c._state.run_id == run.name and not idle(c))):
        return None
    return dict(run_id=run.name, kind="interrupted", label="Interrupted run", stage=info["stage"],
                saved=info["saved"], progress=info, mode="live", held=False, can_restore=False,
                cycle=info["loop_id"]+1, total_cycles=info["total_cycles"],
                specimen_id=info["specimen_id"], test_no=info["test_no"])


def catalog(c):
    root = Path(c._deps.run_root)
    from app.workcell_release import cell_for
    closed = cell_for(c).closures()
    items = []
    for run in root.iterdir():
        if run.name in closed:
            continue
        if run.is_symlink() or not run.is_dir():
            continue
        if not (run / "recovery").is_dir() and not (run / "runtime/live-progress.json").is_file():
            continue
        try:
            path = selection(root, run.name)
            kind = checkpoint_kind(path)
            items.append(dict(run_id=run.name, kind=kind, label=LABELS[kind], saved=path.stat().st_mtime))
        except ERRORS:
            if row := interrupted(c,run):
                items.append({k:row[k] for k in ("run_id","kind","label","saved")})
    return sorted(items, key=lambda i: i["saved"], reverse=True)


def idle(c):
    return not c._admitting_execution and no_active_work(c)


def no_active_work(c):
    """Also usable inside the controller's already-held resume admission."""
    task = getattr(c, "_run_task", None)
    state = c._state
    return not (c._planning_request_lock.locked() or c._planning_handoff_active()
                or getattr(c, "_run_starting", False) or (task and not task.done()) or c._active_safety_sources()
                or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested)


def capture(c):
    """Only at the end of a Live handoff. A failure here must not re-run a task."""
    from app import saved_queue, printer_wait_recovery, run_recovery, equipment_selection_checkpoint
    try:
        state = c._state
        if state.mode == Mode.TEST and state.is_paused and state.run_metadata.get("_virtual_reservations"):
            if idle(c) and not c.snapshot()["is_running"]:
                run = run_directory(c._deps.run_root, state.run_id, exact_child=True)
                saved_queue.save(c, run, c.planning_snapshot())
            return
        if state.mode != Mode.LIVE or not idle(c) or state.stage in (Stage.IDLE, Stage.COMPLETE):
            return
        m, rid, root = state.run_metadata, state.run_id, c._deps.run_root
        run = run_directory(root, rid, exact_child=True)
        folder = run / "recovery"
        if (folder / "results.json").exists():
            return
        review = m.get("latest_error_review") or {}
        if (state.stage == Stage.GUARDIAN and state.is_paused and review.get("action") == "reobserve"
                and review.get("status") == "reviewed" and not m.get("scene_retry")
                and not folder.is_symlink() and not (folder/"return_review.json").exists()):
            from app import scene_recovery
            from app.late_observation import snapshot
            scene_recovery.save(snapshot(c), c.planning_snapshot(), root, rid, review=review)
            _, row, _ = scene_recovery.load(root, rid, returned=True)
            scene_recovery.attach_review(state, row, returned=True)
            return
        if (state.stage == Stage.GUARDIAN and state.is_paused and not m.get("platen_retry")
                and (m.get("utm_clear_execution") or {}).get("failure_code")=="RS_REMOVAL_EVIDENCE_REQUIRED"
                and not (folder/"platen_return.json").exists()):
            from app import platen_return
            platen_return.save(c.snapshot(), c.planning_snapshot(), root, c._deps.agent_context.paths.memory_root, rid)
            return
        if (state.stage == Stage.ERROR and state.is_paused and not folder.is_symlink()
                and not (folder / "qm_disposal.json").exists()):
            from app import qm_disposal
            if qm_disposal._review_expired(state):
                qm_disposal.save(c.snapshot(), c.planning_snapshot(), root,
                                 c._deps.agent_context.paths.memory_root, rid, None)
                return
        review = m.get("qm_result_review") or {}
        if (state.stage == Stage.MANIPULATION and state.is_paused and review.get("status") == "returned"
                and review.get("model_accepted") is True and not review.get("error") and review.get("prior_clearance")
                and not folder.is_symlink() and not (folder / "qm_disposal.json").exists()):
            from app import qm_disposal
            claim = qm_disposal.read(folder / "qm_result.claim")
            qm_disposal.save(c.snapshot(), c.planning_snapshot(), root, c._deps.agent_context.paths.memory_root,
                             rid, claim["removal"])
            return
        if (state.stage == Stage.BO and state.is_paused
                and (m.get("qm_knowledge") or {}).get("decision") == "knowledge_completed"
                and not folder.is_symlink() and not (folder / "qm_bo.json").exists()):
            from app import qm_bo
            qm_bo.save(c.snapshot(), c.planning_snapshot(), root, rid)
            return
        if (state.stage == Stage.KNOWLEDGE and state.is_paused
                and (m.get("qm_analysis") or {}).get("decision") == "analysis_completed"
                and not folder.is_symlink() and not (folder / "qm_knowledge.json").exists()):
            from app import qm_knowledge
            qm_knowledge.save(c.snapshot(), c.planning_snapshot(), root, rid)
            return
        if (state.stage == Stage.ANALYSIS and state.is_paused and (m.get("qm_disposal") or {}).get("verified")
                and not folder.is_symlink() and not (folder / "qm_analysis.json").exists()):
            from app import qm_analysis
            qm_analysis.save(c.snapshot(), c.planning_snapshot(), root, rid)
            return
        if not run.is_dir() or folder.is_symlink() or (folder.exists() and any(
                p.suffix in {".json", ".claim"} and p.name != "queue.json"
                and not (p.stem == "rs_preparation" and (folder / "rs_preparation.claim").is_file())
                for p in folder.iterdir())):
            return
        if m.get("specimen_pipeline") and state.is_paused:
            if not c.snapshot()["is_running"]:
                saved_queue.save(c, run, c.planning_snapshot())
            return
        if (folder / "queue.json").exists():
            return
        if (state.stage == Stage.SPECIMEN and state.is_paused and not m.get("specimen_result")
                and (m.get("rs_preparation") or {}).get("phase") == "blocked"
                and getattr(c, "_pending_rs_fabrication", None) and not (folder / "rs_preparation.claim").exists()):
            from app import rs_checkpoint
            rs_checkpoint.save(state, c.planning_snapshot(), root, c._deps.agent_context.paths.memory_root)
            m["rs_preparation_restore"] = digest(folder / "rs_preparation.json")
            return
        if state.stage in (Stage.VISION, Stage.SPECIMEN, Stage.ERROR) and m.get("specimen_result"):
            snap, plan = c.snapshot(), c.planning_snapshot()
            try:
                printer_wait_recovery.validate_boundary(snap, plan, rid)
            except ValueError:
                pass
            else:
                printer_wait_recovery.save_checkpoint(snap, plan, root, rid)
                return
        if state.stage == Stage.GUARDIAN and state.is_paused and m.get("guardian_recovery_wait"):
            if ((m.get("equipment_agent_payload") or {}).get("failure_code") == "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"
                    and (state.current_experiment_spec or {}).get("qm100t_trial")):
                from app import qm_result_review, qm_receipts
                qm_result_review.save(c.snapshot(), c.planning_snapshot(), root, c._deps.agent_context.paths.memory_root,
                                      rid, qm_receipts.registered_flow(state))
                return
            equipment_selection_checkpoint.save_checkpoint(c.snapshot(), c.planning_snapshot(), root, rid)
        elif state.stage == Stage.ERROR and m.get("equipment_agent_payload"):
            run_recovery.save_checkpoint(c.snapshot(), c.planning_snapshot(), root, rid)
    except ERRORS as exc:
        logger.info("No restorable Live checkpoint for %s (%s)", c._state.run_id, type(exc).__name__)


def read(c, rid):
    from app import saved_queue, printer_wait_recovery as printer, run_recovery, scene_recovery, equipment_selection_checkpoint
    root, ctx = c._deps.run_root, c._deps.agent_context
    path = selection(root, rid)
    version = digest(path)
    kind = checkpoint_kind(path)
    proof = None
    if kind == "results":
        from app import result_continuation
        state, _ = result_continuation.load(c, rid)
    elif kind == "rs_preparation":
        from app import rs_checkpoint
        state, _ = rs_checkpoint.load(c, path)
    elif kind == "queue":
        state, _ = saved_queue.load(c, path)
    elif kind in ("scene_review", "return_review"):
        state, _, _ = scene_recovery.load(root, rid, returned=kind == "return_review")
    elif kind in MODULES:
        module = importlib.import_module("app." + MODULES[kind])
        result = module.load(root, ctx.paths.memory_root, rid)
        state = result[0]
        if kind == "platen_return":
            kind = "qm_disposal"  # same physical review, start route and owner
        if kind in {"qm_disposal", "qm_result"}:
            proof = result[2]
    else:
        if kind == "printer_wait":
            data = printer.load_checkpoint(root, rid)
            require(digest(data["transcript_path"]) == data["transcript_sha256"])
        elif kind == "equipment_selection":
            data = equipment_selection_checkpoint.load_checkpoint(root, rid, ctx)
        else:
            data = run_recovery.read_checkpoint(root, rid)
        state = OrchestratorState.model_validate(data["snapshot"]["state"])
    require(state.run_id == rid and selection(root, rid) == path and digest(path) == version)
    return state, kind, version, proof


async def inspect_run(c, rid):
    from app.workcell_release import cell_for
    require(rid not in cell_for(c).closures())
    run = run_directory(c._deps.run_root, rid, exact_child=True)
    try:
        state, kind, version, proof = await asyncio.to_thread(read, c, rid)
    except ERRORS:
        if row := await asyncio.to_thread(interrupted, c, run):
            return row
        raise
    meta, spec = state.run_metadata, state.current_experiment_spec
    free = idle(c) and not c._error_resume_lock.locked()
    current = c._state
    held = free and current.run_id == rid and current.is_paused and current.stage == state.stage
    if kind in {"qm_result", "qm_disposal", "qm_analysis", "qm_knowledge", "qm_bo", "results"}:
        held = held and current == state
    cycles = (meta.get("planning_cycle_contract") or {}).get("total_cycles")
    if kind == "queue":
        cycles = meta["_planning_resume_context"]["total_cycles"]
    detail = dict(run_id=rid, version=version, kind=kind, label=LABELS[kind], mode=state.mode.value,
                  stage=state.stage.value, cycle=state.loop_count+1, total_cycles=cycles,
                  specimen_id=spec.get("specimen_id"), test_no=(spec.get("qm100t_trial") or {}).get("test_no"),
                  held=held, can_restore=free and current.stage == Stage.IDLE and not current.is_paused)
    activity = await asyncio.to_thread(reconcile_progress, c, run, legacy=True)
    if (activity and activity["loop_id"] == state.loop_count
            and activity["specimen_id"] == spec.get("specimen_id")):
        detail["progress"] = activity
        if held and (observation := _latest_wait(c)) and observation["step_id"] == activity["step_id"]:
            detail["followup"] = observation
    if kind == "return_review" and held:
        marker = current.run_metadata.get("return_review_wait") or {}
        if marker.get("review") and not marker.get("status"):
            detail["recovery_binding"] = dict(robot_run_id=meta["mtc_execution"]["robot_run_id"],
                                              placement_id=marker["placement"]["placement_id"])
    if proof and kind == "qm_result":
        if held:
            detail["review_binding"] = dict(test_no=proof["trial"]["test_no"], specimen_id=proof["specimen_id"],
                source_execution_id=proof["workflow"], flow_digest=proof["trial"]["flow_digest"],
                csv_sha256=proof["csv_sha256"])
    elif proof:
        from orchestrator.cycle_progress import is_final_review
        if proof.get("declined_step"):
            detail.update(label="Specimen disposal · start declined", not_dispatched=True)
        elif proof.get("source_session"):
            detail.update(label=LABELS["platen_return"], retry_of=proof["source"])
        if proof.get("native_review") and is_final_review(state):
            detail["continue_results"] = True
        detail.update(test_no=proof["test_no"], task_id=proof["task"]["task_id"], revision=proof["task"]["revision"])
        if held:
            detail["binding"] = dict(robot_run_id=proof["transfer_id"], test_no=proof["test_no"],
                                     specimen_id=proof["specimen_id"], session_id=proof["session_id"],
                                     csv_sha256=proof["csv_sha256"], task_sha256=proof["task_sha256"],
                                     task_id=proof["task"]["task_id"], revision=proof["task"]["revision"])
    return detail


async def restore(c, rid, version, *, empty_pan_confirmed=False):
    """Caller holds the admission lock. Only restoration owners are reachable here."""
    from app import saved_queue, printer_wait_recovery, run_recovery, scene_recovery, equipment_selection_checkpoint
    root = c._deps.run_root

    def check():
        from app.workcell_release import cell_for
        require(rid not in cell_for(c).closures())
        require(idle(c) and c._state.stage == Stage.IDLE and not c._state.is_paused)
        path = selection(root, rid)
        require(digest(path) == version)
        return path

    path = check()
    kind = checkpoint_kind(path)
    if kind == "results":
        from app import result_continuation
        state, plan = await asyncio.to_thread(result_continuation.load, c, rid)
        check()
        install_session(c, state, plan)
        return dict(ok=True, run_id=rid, status="held", actuation_performed=False)
    if kind == "rs_preparation":
        from app import rs_checkpoint
        state, plan = await asyncio.to_thread(rs_checkpoint.load, c, path)
        check()
        install_session(c, state, plan)
        c._run_workcell = (None, None)
        c._rs_startup_permit = c._rs_service_review = c._pending_rs_fabrication = None
        c._workcell_camera = c._recovered_workcell = c._recovery_revision = None
        c._workcell_review = (None, 0, {})
        return dict(ok=True, run_id=rid, status="workcell_review_required", actuation_performed=False)
    if kind == "queue":
        state, plan = saved_queue.load(c, path)
        check()
        install_session(c, state, plan)
        if state.mode == Mode.TEST:
            return dict(ok=True, run_id=rid, status="paused", actuation_performed=False)
        c._run_workcell = c._recovered_workcell = c._recovery_revision = None
        c._workcell_review = (None, 0, {})
        c._rs_startup_permit = None
        c._rs_service_review = None
        return dict(ok=True, run_id=rid, status="workcell_review_required", actuation_performed=False)
    if kind in ("scene_review", "return_review"):
        return scene_recovery.restore(c, rid, returned=kind == "return_review")
    if kind == "printer_wait":
        return printer_wait_recovery.restore_checkpoint(c, rid, empty_pan_confirmed=empty_pan_confirmed)
    if kind == "equipment_selection":
        return equipment_selection_checkpoint.restore_checkpoint(c, rid)
    if kind == "checkpoint":
        if rejection := await c._plc_service_start_rejection():
            return rejection
        check()
        return run_recovery.restore_checkpoint(c, rid)
    return await importlib.import_module("app." + MODULES[kind]).restore(c, rid)


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: str = Field(pattern="^[a-f0-9]{64}$")
    empty_pan_confirmed: StrictBool = False


async def robot_ready():
    from device_bridges.lerobot import saved_runs as robot
    try:
        status = await asyncio.wait_for(robot._request("GET", "/status", "physical"), timeout=3)
        b = status["backend"]
        return (not status.get("active_run") and b["ready"] is True and b["busy"] is False
                and b["connected"] is True and b["recovery_required"] is False and not b.get("attachment")
                and b["environment"] == "physical" and b["mode"] == "planning")
    except (HTTPException, *ERRORS):
        return False



def _waiting_key(c):
    """Identify a paused work item without acquiring a command or changing its reservation."""
    from utils.utm_clear_cycle import matches
    s = c._state
    if s.mode != Mode.LIVE or not s.is_paused or s.stage in {Stage.IDLE, Stage.COMPLETE}:
        return None
    item = s.run_metadata.get("workcell")
    if (not matches(s, item) or not item.get("id") or not item.get("specimen_id")
            or item.get("status") not in {"unknown", "held", "running", "reconciliation_required", "waiting"}
            or c._error_resume_lock.locked() or not idle(c)):
        return None
    return (s.run_id, s.experiment_id, s.loop_count, item["specimen_id"], item["id"], s.stage.value)


async def _observe_wait(c, prior):
    """Use the normal failure owners even with no browser. Never enter a tool or a workflow."""
    import time
    from agents.core.orchestrator.error_recovery import inspect_owners
    state = c._state
    key = _waiting_key(c)
    if key is None:
        return None
    same = prior and prior[0] is state and prior[1] == key
    deps = c._deps
    run = run_directory(deps.run_root, key[0], exact_child=True)
    item = await asyncio.to_thread(reconcile_progress, c, run, legacy=True)
    if (not item or item.get("partial_tail") or item["step_id"] != key[4] or item["loop_id"] != key[2]
            or item["specimen_id"] != key[3] or c._state is not state or _waiting_key(c) != key):
        return None
    owners = await inspect_owners(deps.agent_context, state, deps.agent_registry)
    if c._state is not state or _waiting_key(c) != key:
        return None
    fields = ("status", "execution_id", "execution_state", "ready", "links_ready", "next_action", "error_type", "target_review")
    summary = {name: {k: facts[k] for k in fields if k in facts} for name, facts in owners.items()}
    packet = dict(operation=item["operation"], step_id=item["step_id"], last_completed=item["last_completed"],
                  workcell_status=item.get("workcell_status"), owners=summary)
    if not same or packet != prior[2]:
        # Stream a view update without appending to the experiment's signed journals.
        from datetime import datetime, timezone
        await c._broadcast_event(dict(type="run.observed", event_type="run.observed",
            run_id=state.run_id, experiment_id=state.experiment_id, level="INFO",
            ts=datetime.now(timezone.utc).isoformat(), message="Paused workcell observation updated.",
            payload=dict(packet, presentation_only=True)))
    if c._state is not state or _waiting_key(c) != key:
        return None
    return state, key, packet, time.time(), prior[4] + 1 if same else 1


async def _watch_waiting(c):
    import logging
    from app.workcell_release import reconcile
    while True:
        try:
            c._waiting_observation = await _observe_wait(c, getattr(c, "_waiting_observation", None))
        except Exception as exc:
            if getattr(c, "_waiting_observation", None) is not None:
                logging.getLogger(__name__).info("Paused run observation lost (%s)", type(exc).__name__)
            c._waiting_observation = None
        try:
            await reconcile(c)
        except Exception:
            logger.exception("Workcell lease reconciliation deferred.")
        await asyncio.sleep(10)


def _latest_wait(c):
    import time
    row = getattr(c, "_waiting_observation", None)
    if (row and c._state is row[0] and _waiting_key(c) == row[1] and 0 <= time.time() - row[3] < 30):
        return dict(row[2], checked_at=row[3], checks=row[4])
    return None


def install(app, services):
    from app import device_recovery

    @app.get("/api/runtime/device-recovery")
    async def recovery_status(request: Request, response: Response):
        local(request)
        response.headers["Cache-Control"] = "no-store"
        return device_recovery.status(services.controller)

    @app.on_event("startup")
    async def watch_paused_runs():
        app.state.printer_observer = asyncio.create_task(device_recovery.on_startup(services.controller))
        app.state.paused_run_observer = asyncio.create_task(_watch_waiting(services.controller))

    @app.on_event("shutdown")
    async def close_paused_run_observer():
        services.controller._closing_print_observer = True
        tasks = [getattr(app.state, name, None) for name in ("paused_run_observer", "printer_observer")]
        for task in tasks:
            if task:
                task.cancel()
        await asyncio.gather(*(task for task in tasks if task), return_exceptions=True)

    @app.get("/api/saved-runs")
    async def index(request: Request, response: Response):
        local(request)
        response.headers["Cache-Control"] = "no-store"
        c = services.controller
        return dict(items=await asyncio.to_thread(catalog, c), current=c._state.run_id)

    @app.get("/api/saved-runs/{rid}")
    async def details(request: Request, response: Response, rid: str):
        local(request)
        response.headers["Cache-Control"] = "no-store"
        try:
            row = await inspect_run(services.controller, rid)
            if row.get("binding") or row.get("recovery_binding"):
                row["robot_ready"] = await robot_ready()
            return row
        except ERRORS as exc:
            raise HTTPException(409, "This checkpoint no longer matches the saved experiment.") from exc

    @app.post("/api/saved-runs/{rid}/restore")
    async def restore_selected(request: Request, rid: str, selection: Selection):
        local(request)
        c = services.controller
        async with c._error_resume_lock:
            try:
                return await restore(c, rid, selection.version, empty_pan_confirmed=selection.empty_pan_confirmed)
            except ERRORS as exc:
                reason = str(exc) if isinstance(exc, ValueError) else ""
                raise HTTPException(409, reason[:200] or "Unable to restore. Refresh and check the run.") from exc
