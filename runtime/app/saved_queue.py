"""Restart an inactive Live queue using the existing workcell and publication journals."""
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import tempfile

from app.printer_wait_recovery import digest
from app.run_recovery import run_directory
from experiments.resource_claims import ClaimStore
from experiments.specimen_queue import MONITORED
from orchestrator.approval_binding import fingerprint, graph_config_digest
from orchestrator.state import Mode, Stage, OrchestratorState


def check(ok):
    if not ok:
        raise ValueError("The saved queue no longer matches its original review or tasks.")


def evidence(c, run, state, plan):
    """Read only. Never open a dispatch transaction just to display a checkpoint."""
    m = state.run_metadata
    if state.mode == Mode.TEST:
        from app.virtual_checkpoint import load as virtual_load
        check(state.run_id == run.name and state.is_paused and state.experiment_id)
        virtual_load(state, m["_planning_resume_context"]["total_cycles"])
        origin = run_directory(run.parent, plan["planning_session_id"], exact_child=True)
        transcript = origin / "live_planning_transcript.jsonl"
        check(transcript.resolve() == transcript and Path(plan["transcript_path"]).resolve() == transcript)
        return dict(transcript=digest(transcript), graph=graph_config_digest(c._active_graph_config()))
    b = m["orchestrator_planning_boundary"]
    ctx = m["_planning_resume_context"]
    check(state.mode == Mode.LIVE and state.stage not in (Stage.IDLE, Stage.COMPLETE)
          and state.is_paused and state.run_id == run.name and state.experiment_id
          and not (state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
                   or m.get("active_safety_sources")) and b["workcell_review_required"] is True
          and ctx["kind"] == "planning_cycle_series" and ctx["total_cycles"] == m["specimen_pipeline"]["limit"])
    session = plan["planning_session_id"]
    source = (m.get("experimental_setup_source") or {}).get("session_id")
    check(session == state.run_id or (source and source == session))
    origin = run_directory(run.parent, session, exact_child=True)
    transcript = origin / "live_planning_transcript.jsonl"
    check(transcript.resolve() == transcript and Path(plan["transcript_path"]).resolve() == transcript)
    if session != state.run_id:
        check(json.loads((origin / "experimental_setup.json").read_text())["session_id"] == session)
    path = ClaimStore(c._paths.memory_root).path.resolve()
    series = json.dumps([state.run_id, state.experiment_id])
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        record = db.execute("SELECT body FROM workcell_reviews WHERE id=?", (b["workcell_review_id"],)).fetchone()
        check(record)
        review = json.loads(record["body"])
        check(fingerprint(review) == b["workcell_review_id"] and review["boundary"] == b["key"]
              and review["series"] == series and review["graph"] == graph_config_digest(c._active_graph_config()))
        schedule = review["inputs"]["schedule"]
        revision = fingerprint(schedule)
        check(schedule["limit"] == ctx["total_cycles"] and 1 <= ctx["cycle_index"] <= schedule["limit"])
        rows = [dict(row) for row in db.execute(
            "SELECT * FROM specimen_pipeline WHERE series=? ORDER BY ordinal", (series,))]
        waiting = db.execute("SELECT * FROM printer_preflight WHERE series=?", (series,)).fetchone()
    allowed = MONITORED | {"ready", "waiting_approval", "waiting_input", "accepted"}
    check(all(r["status"] in allowed and r["revision"] == revision and r["ordinal"] == n
              for n, r in enumerate(rows, 1)))
    if any(r["status"] != "accepted" for r in rows):
        check(any(r["ordinal"] == ctx["cycle_index"] and r["specimen"] == ctx["current_spec"]["specimen_id"]
                  for r in rows))
    else:
        check(waiting and waiting["revision"] == revision and ctx["phase"] == "printer_preflight"
              and waiting["ordinal"] == len(rows)+1 == ctx["cycle_index"] and waiting["intent"] == fingerprint(ctx))
    return dict(transcript=digest(transcript), journal=fingerprint([rows, dict(waiting) if waiting else None]))


def save(c, run, plan):
    check(not plan["is_planning_busy"] and plan["state"]["run_id"] == run.name)
    session = {key: plan[key] for key in ("transcript_path", "planning_session_id")}
    write(c, run, c._state, session)


def write(c, run, state, session):
    """Seal the paused state against the same journal for manual and restart recovery."""
    body = dict(schema="virtual_queue.v1" if state.mode == Mode.TEST else "live_queue.v1", state=state.model_dump(mode="json"), plan=session,
                evidence=evidence(c, run, state, session))
    directory = run / "recovery"
    directory.mkdir(exist_ok=True, mode=0o700)
    check(directory.resolve() == directory)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w") as tmp:
        path = Path(tmp.name)
        try:
            json.dump(dict(body=body, digest=fingerprint(body)), tmp, allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            path.replace(directory / "queue.json")
        finally:
            path.unlink(missing_ok=True)
    for parent in (directory, run):
        fd = os.open(parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def load(c, path):
    env = json.loads(path.read_text())
    body = env["body"]
    check(env["digest"] == fingerprint(body))
    check(body["schema"] == ("virtual_queue.v1" if body["state"]["mode"] == Mode.TEST else "live_queue.v1"))
    state = OrchestratorState.model_validate(body["state"])
    check(body["evidence"] == evidence(c, path.parent.parent, state, body["plan"]))
    return state, body["plan"]
