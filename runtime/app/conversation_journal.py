"""Durable, browser-bound turn identities, delivery receipts and cursor events.

Keep private questions, model payloads, attachment bytes, cookies and raw
transcripts out of the database. The original owners retain their records.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

COLUMNS = "turn_id,thread_id,client_turn_id,session_id,run_id,route_revision,target,status"
PAGE = 100


def worker_gone(pid):
    """No timeout on a healthy long-running owner. Signal zero probes existence on POSIX."""
    if os.name != "posix" or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


class Journal:
    def __init__(self, memory_root: Path, receipts=None):
        self.receipts = receipts
        self.folder = memory_root / "private_live_chat"

    @contextmanager
    def connect(self, write=False):
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.folder / "events.sqlite3", timeout=3)) as db, db:
                db.row_factory = sqlite3.Row
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS turns (
                        turn_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, client_turn_id TEXT NOT NULL,
                        session_id TEXT NOT NULL, run_id TEXT NOT NULL, route_revision TEXT,
                        target TEXT NOT NULL, status TEXT NOT NULL,
                        principal TEXT NOT NULL, digest TEXT NOT NULL, refs TEXT NOT NULL,
                        UNIQUE(thread_id,client_turn_id));
                    CREATE TABLE IF NOT EXISTS active (
                        turn_id TEXT PRIMARY KEY REFERENCES turns(turn_id), worker_pid INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS events (
                        seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                        thread_id TEXT NOT NULL, turn_id TEXT NOT NULL REFERENCES turns(turn_id),
                        timestamp TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, refs TEXT NOT NULL);
                    CREATE INDEX IF NOT EXISTS ordered_thread ON events(thread_id,seq);
                """)
                other = db.execute(
                    "SELECT * FROM active WHERE worker_pid != ?", (os.getpid(),)
                ).fetchall()
                lost = [row["turn_id"] for row in other if worker_gone(row["worker_pid"])]
                db.execute("BEGIN IMMEDIATE" if write or lost else "BEGIN")
                for key in lost:
                    self.reconcile(db, key)
                yield db
        except (OSError, sqlite3.Error):
            raise HTTPException(
                503, "Conversation storage unavailable. Retry the same request."
            ) from None

    def reconcile(self, db, key):
        """Resolve interrupted delivery from its receipt. Never call an owner a second time."""
        if not db.execute("DELETE FROM active WHERE turn_id=?", (key,)).rowcount:
            return
        row = dict(db.execute(f"SELECT {COLUMNS} FROM turns WHERE turn_id=?", (key,)).fetchone())
        status = "failed"
        refs = {"interrupted": True, "error_status": 409}
        if row["target"] == "operation" and self.receipts:
            stored = self.receipts.lookup("turn:" + key)
            if stored:
                receipt = {
                    "operation": stored["operation"],
                    "receipt_id": stored["id"],
                    "status": stored["status"],
                    "ok": stored["status"] == "completed",
                }
                refs.update(
                    operation=receipt["operation"],
                    receipt_id=receipt["receipt_id"],
                    receipt=receipt,
                )
                if stored["status"] in ("completed", "failed"):
                    status = "answered"
                    refs.pop("error_status")
        db.execute(
            "UPDATE turns SET status=?, refs=? WHERE turn_id=?", (status, json.dumps(refs), key)
        )
        self.event(db, {**row, "status": status}, "turn." + status, refs)

    @staticmethod
    def event(db, row, kind, refs):
        db.execute(
            """INSERT INTO events(event_id,thread_id,turn_id,timestamp,kind,status,refs)
               VALUES(?,?,?,?,?,?,?)""",
            (
                uuid4().hex,
                row["thread_id"],
                row["turn_id"],
                datetime.now(UTC).isoformat(),
                kind,
                row["status"],
                json.dumps(refs),
            ),
        )

    def reserve(self, principal, turn, digest):
        with self.connect(write=True) as db:
            thread = db.execute(
                "SELECT principal,session_id,run_id,route_revision FROM turns WHERE thread_id=? LIMIT 1",
                (turn["thread_id"],),
            ).fetchone()
            if thread:
                if thread["principal"] != principal:
                    raise HTTPException(404, "Conversation unavailable.")
                if any(thread[k] != turn[k] for k in ("session_id", "run_id", "route_revision")):
                    raise HTTPException(
                        409, "This conversation belongs to another Live destination."
                    )
            prior = db.execute(
                f"SELECT {COLUMNS},digest FROM turns WHERE thread_id=? AND client_turn_id=?",
                (turn["thread_id"], turn["client_turn_id"]),
            ).fetchone()
            if prior:
                stored = dict(prior)
                if stored.pop("digest") != digest:
                    raise HTTPException(409, "Client turn ID already used for another request.")
                return stored, False
            row = {**turn, "turn_id": uuid4().hex, "status": "queued"}
            db.execute(
                f"INSERT INTO turns({COLUMNS}, principal,digest,refs) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (*[row[k] for k in COLUMNS.split(",")], principal, digest, "{}"),
            )
            db.execute("INSERT INTO active VALUES(?,?)", (row["turn_id"], os.getpid()))
            self.event(db, row, "turn.opened", {})
            return row, True

    def record(self, row, status, refs=None, details=()):
        final = {**row, "status": status}
        with self.connect(write=True) as db:
            updated = db.execute(
                """UPDATE turns SET status=?,refs=? WHERE turn_id=? AND status IN ('queued','running')""",
                (status, json.dumps(refs or {}), row["turn_id"]),
            )
            if updated.rowcount:
                if status != "running":
                    db.execute("DELETE FROM active WHERE turn_id=?", (row["turn_id"],))
                for kind, detail in details:
                    self.event(db, row, kind, detail)
                self.event(db, final, "turn." + status, refs or {})
        return final

    def get(self, principal, turn_id):
        with self.connect() as db:
            row = db.execute(
                f"SELECT {COLUMNS},refs FROM turns WHERE turn_id=? AND principal=?",
                (turn_id, principal),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Turn unavailable.")
            data = dict(row)
            data.update(json.loads(data.pop("refs")))
            return data

    def events(self, principal, thread_id, after):
        with self.connect() as db:
            rows = db.execute(
                """SELECT e.*,t.client_turn_id,t.target,t.session_id,t.run_id,t.route_revision
                   FROM events e JOIN turns t ON t.turn_id=e.turn_id
                   WHERE t.principal=? AND e.thread_id=? AND e.seq>? ORDER BY e.seq LIMIT ?""",
                (principal, thread_id, after, PAGE + 1),
            ).fetchall()
        events = []
        for row in rows[:PAGE]:
            data = dict(row)
            data.update(json.loads(data.pop("refs")))
            events.append(data)
        return {
            "events": events,
            "next_cursor": events[-1]["seq"] if events else after,
            "has_more": len(rows) > PAGE,
        }
