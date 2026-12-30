"""Live transfer evidence. The scale owner supplies frames; analysis never polls it."""
from contextlib import closing
import json
import math
import sqlite3
import time
from statistics import median

from experiments.resource_claims import ClaimStore
from experiments.workcell import WEIGH_ROUTES
from orchestrator.approval_binding import fingerprint

WEIGH = set(WEIGH_ROUTES)


def required(state):
    spec = state.current_experiment_spec or {}
    return (getattr(state.mode, "value", state.mode) == "live" and
            (spec.get("cas_scale") is not None or (spec.get("mtc_task") or {}).get("task_id") in WEIGH))


def job_id(specimen):
    post = ((specimen.get("print_result") or {}).get("post_publish_status") or {})
    return str(specimen.get("print_job_id") or post.get("task_id") or "")


def _scope(state):
    spec = state.current_experiment_spec
    specimen = state.run_metadata.get("specimen_result") or {}
    job = job_id(specimen)
    if not job or not spec.get("specimen_id") or specimen.get("specimen_id") != spec["specimen_id"]:
        raise ValueError("Missing matching print job")
    return dict(run_id=state.run_id, experiment_id=state.experiment_id, loop_id=f"loop-{state.loop_count}",
                specimen_id=spec["specimen_id"], print_job_id=job, target="physical")


def binding(owner):
    rows = [p for p in owner.profiles() if p["module_id"] == "cas_mwii_plus" and p["module_available"]]
    if len(rows) != 1:
        raise ValueError("Select one CAS MWII Plus")
    profile, = rows
    s = owner.status(profile["id"])
    if (s["state"] != "connected" or s["needs_reconnect"] or not s.get("session_id")
            or s.get("polling") or s["saved_revision"] != profile["revision"]):
        raise ValueError("Connect CAS MWII Plus with polling off")
    return dict(profile_id=profile["id"], session_id=s["session_id"], revision=profile["revision"])


# Reuse the transfer window's 0.1 g stability band for residual empty-pan drift.
ZERO_BAND_G = .1


def _window(rows, at, *, empty=False):
    if len(rows) != 3 or not math.isfinite(at) or at > time.time() + .1:
        raise ValueError("Invalid scale sample window")
    seq = [r["sequence"] for r in rows]
    times = [r["received_at"] for r in rows]
    if (any(type(i) is not int or i < 1 for i in seq) or seq != sorted(set(seq))
            or times != sorted(set(times)) or not 0 <= at - times[0] <= 12 or times[-1] > at):
        raise ValueError("Expired or reused scale frames")
    grams = []
    for row in rows:
        value = row["values"]["weight"]
        factor = {"mg":.001, "g":1., "kg":1000.}.get(row["units"]["weight"])
        if (not factor or row["kind"] != "measurement" or row["valid"] is not True or row.get("stable") is False
                or type(value) not in (float, int) or not math.isfinite(value)):
            raise ValueError("Invalid CAS frame")
        g = value * factor
        if not math.isfinite(g) or (abs(g) > ZERO_BAND_G if empty else g < 0):
            raise ValueError("CAS reading outside the empty-pan band" if empty else "Invalid CAS frame")
        grams.append(g)
    if max(grams) - min(grams) > ZERO_BAND_G + 1e-9:
        raise ValueError("Unstable CAS readings")
    return median(grams)


def tare_offset_g(rows, at=None):
    return _window(rows, rows[-1]["received_at"] if at is None else at, empty=True)


def _sample(state):
    spec = state.current_experiment_spec
    task = spec["mtc_task"]
    record = state.run_metadata["mtc_execution"]
    run = record["receipt"]
    readings = run.get("measurements") or {}
    if (not required(state) or not record.get("robot_run_id") or run.get("robot_run_id") != record["robot_run_id"]
            or run.get("status") != "SUCCEEDED" or run.get("plan_only") is not False or run.get("measurement_error")
            or run.get("research") != _scope(state) or run.get("mode") != "planning"
            or task.get("target") != "physical" or task["task_id"] not in WEIGH
            or any(task[k] != run.get(k) for k in ("task_id","mode","revision")) or len(readings) != 1):
        raise ValueError("Missing or mismatched weighing execution")
    job, sample = next(iter(readings.items()))
    if (not job or job != sample["job_id"] or sample.get("measurement_state") != "measured"
            or run["node_states"].get(sample["node_id"]) != "SUCCESS"
            or run["utm_placement"]["node_id"] != sample["node_id"]
            or run["utm_placement"]["robot_run_id"] != record["robot_run_id"]
            or any(sample.get("scale_"+k) != spec["cas_scale"][k] for k in ("profile_id","session_id","revision"))):
        raise ValueError("CAS sample does not match transfer")
    return sample


def seal(state, root, tare, gross):
    sample = _sample(state)
    at = sample["measurement_at"]
    if (not gross or not tare or [r["sequence"] for r in gross] != sample["weight_sequences"]
            or tare[-1]["sequence"] >= gross[0]["sequence"] or tare[-1]["received_at"] >= gross[0]["received_at"]
            or not 0 <= time.time()-at <= 600 or not 0 <= at-tare[0]["received_at"] <= 600):
        raise ValueError("Foreign or expired frames")
    loaded = _window(gross, at)
    empty = tare_offset_g(tare)
    if loaded <= empty or not math.isclose(loaded, sample["weight_g"], abs_tol=1e-7):
        raise ValueError("Invalid net mass")
    scale = state.current_experiment_spec["cas_scale"]
    proof = dict(identity=_scope(state), scale=scale, robot_run_id=state.run_metadata["mtc_execution"]["robot_run_id"],
                 job=sample["job_id"], tare=tare, gross=gross, tare_offset_g=empty, gross_g=loaded,
                 mass_g=loaded-empty, source="cas_received_tare_corrected",
                 sample_hash=fingerprint(sample), estimated=False)
    key = fingerprint(proof)
    with ClaimStore(root).transaction() as db:
        db.execute("CREATE TABLE IF NOT EXISTS mass_receipts (identity TEXT PRIMARY KEY, hash TEXT, body TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS mass_frames (session TEXT, seq INTEGER, PRIMARY KEY(session,seq))")
        try:
            db.execute("INSERT INTO mass_receipts VALUES(?,?,?)",
                       (fingerprint(proof["identity"]), key, json.dumps(proof, allow_nan=False)))
            db.executemany("INSERT INTO mass_frames VALUES(?,?)", [(scale["session_id"],r["sequence"]) for r in tare+gross])
        except sqlite3.IntegrityError as exc:
            raise ValueError("CAS evidence already allocated") from exc
    state.run_metadata["transfer_mass"] = {**proof,"sha256":key}


def require(state, root=None):
    proof = dict(state.run_metadata.get("transfer_mass") or {})
    key = proof.pop("sha256", None)
    if (not key or key != fingerprint(proof) or proof.get("identity") != _scope(state)
            or proof["sample_hash"] != fingerprint(_sample(state))
            or proof["robot_run_id"] != state.run_metadata["mtc_execution"]["robot_run_id"]):
        raise ValueError("CAS mass evidence required for this specimen")
    if root is not None:
        # Evidence lookup must never create a new claims database or acquire a
        # write lock on the equipment scheduler after a reboot.
        path = ClaimStore(root).path.resolve()
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                row = db.execute("SELECT hash,body FROM mass_receipts WHERE identity=?",
                                 (fingerprint(proof["identity"]),)).fetchone()
        except sqlite3.Error as exc:
            raise ValueError("CAS receipt store unavailable") from exc
        if not row or row[0] != key or fingerprint(json.loads(row[1])) != key:
            raise ValueError("CAS receipt not present in local store")
    return {**proof,"sha256":key}


def capture(state, ctx, tare=None):
    owner = ctx.tools.resource("serial.existing_owner")()
    scale = state.current_experiment_spec["cas_scale"]
    if not owner or binding(owner) != scale:
        raise ValueError("CAS binding changed")
    if tare is None:
        _scope(state)
        started = time.time()
        seq = owner.zero_for_transfer(scale)
        rows = owner.transfer_frames(scale, seq)
        tare_offset_g(rows, time.time())
        if binding(owner) != scale:
            raise ValueError("CAS binding changed during tare")
        if rows[0]["received_at"] < started:
            raise ValueError("CAS tare predates the task")
        return rows
    gross = owner.transfer_frames(scale, _sample(state)["weight_sequences"])
    seal(state, ctx.paths.memory_root, tare, gross)
