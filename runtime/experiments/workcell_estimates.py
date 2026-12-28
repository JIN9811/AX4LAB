"""Job-bound estimates and bounded observations from completed Live work."""

import logging
import sqlite3
from datetime import datetime
from statistics import median

from utils.printer_wait_timing import positive, slicer_duration_evidence

log = logging.getLogger(__name__)


def epoch(value, default=0):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError):
        return default


def print_eta(row, now, seconds, slicer=None, sample=None):
    """Return remaining seconds, source and drift relative to the initial ETA."""
    started = epoch(row.get("fabrication_started"), now)
    elapsed = max(0, now - started)
    default = slicer or seconds
    source = "slicer" if slicer else "estimate"
    remaining = default - elapsed
    if sample and sample["id"] == row.get("print_job_id") and sample["time"] >= started:
        minutes, percent = sample.get("minutes"), sample.get("percent")
        if minutes:
            remaining = minutes * 60 - (now - sample["time"])
            source = "printer"
        elif percent and 0 < percent < 100:
            remaining = 100 * (sample["time"] - started) / percent - elapsed
            source = "progress"
    remaining = max(1, round(remaining))
    return remaining, source, round(elapsed + remaining - default)


def duration(packet):
    try:
        return slicer_duration_evidence(packet)["duration_sec"]
    except (OSError, ValueError, OverflowError, TypeError, AttributeError):
        return None


def observed(row, spans):
    """Learn from accepted spans only. Every sample is an elapsed second count."""
    if row["status"] != "accepted":
        return {}
    values = {}
    if not row.get("finish_after_gap") and row.get("fabrication_finished") and row.get("fabrication_started"):
        a, b = (epoch(row[k]) for k in ("fabrication_started", "fabrication_finished"))
        if 0 < a < b:
            values["print_s"] = b - a
    for span in spans:
        if span["stage"] in ("load", "test", "unload"):
            a, b = epoch(span["start"]), epoch(span.get("end"))
            if 0 < a < b:
                key = span["stage"] + "_s"
                values[key] = values.get(key, 0) + b - a
                if key == "test_s" and (end := epoch(row.get("accepted_at"))) > b:
                    values["after_test_s"] = end - b
    return {k: round(v) for k, v in values.items() if 1 <= v <= 365 * 86400}


def update_history(root, run, samples, printers):
    """Idempotent upserts. Store no geometry, operator data or device credentials."""
    if not root:
        return {}
    history = {}
    try:
        db = sqlite3.connect(root / "workcell_durations.sqlite3", timeout=0.15)
        try:
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS observation (
                    run TEXT, ordinal INTEGER, printer TEXT, stage TEXT, seconds INTEGER,
                    PRIMARY KEY (run, ordinal, stage))""")
                db.executemany(
                    "INSERT OR IGNORE INTO observation VALUES (?,?,?,?,?)",
                    [
                        (run, n, printer, k, v)
                        for n, printer, sample in samples
                        for k, v in sample.items()
                    ],
                )
                for p in printers:
                    if samples:
                        db.execute(
                            """DELETE FROM observation WHERE printer=? AND rowid NOT IN
                            (SELECT rowid FROM observation WHERE printer=? ORDER BY rowid DESC LIMIT 160)""",
                            (p, p),
                        )
                    times = {}
                    for key, seconds in db.execute(
                        "SELECT stage, seconds FROM observation WHERE printer=? ORDER BY rowid DESC",
                        (p,),
                    ):
                        if positive(seconds):
                            times.setdefault(key, []).append(seconds)
                    history[p] = {k: round(median(v[:15])) for k, v in times.items()}
        finally:
            db.close()
    except (sqlite3.Error, OSError):
        log.warning("Workcell timing history unavailable. Keeping run estimates.")
    return history


def read_history(root, printers):
    """Open an existing Live calibration read-only, including from a virtual run."""
    from contextlib import closing

    if not root or not (path := root / "workcell_durations.sqlite3").is_file():
        return {}
    history = {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.15)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='observation'").fetchone():
                return {}
            for printer in printers:
                times = {}
                for key, seconds in db.execute(
                    "SELECT stage, seconds FROM observation WHERE printer=? ORDER BY rowid DESC LIMIT 160",
                    (printer,),
                ):
                    if positive(seconds):
                        times.setdefault(key, []).append(seconds)
                history[printer] = {k: round(median(v[:15])) for k, v in times.items()}
    except (sqlite3.Error, OSError):
        log.warning("No previous calibration available for this workcell.")
    return history
