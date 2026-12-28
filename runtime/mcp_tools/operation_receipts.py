"""Persist operator intent and a small receipt, never raw arguments or tool output."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


class Receipts:
    def __init__(self, memory_root: Path):
        self.file = memory_root / "workbench" / "mcp.sqlite3"

    @contextmanager
    def connect(self):
        self.file.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.file, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY, retry TEXT UNIQUE, operation TEXT NOT NULL, digest TEXT NOT NULL,
                status TEXT NOT NULL, reference TEXT, updated TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS recent ON calls(operation,updated)")
            yield db

    def start(self, operation: str, args: dict, key: str | None):
        digest = hashlib.sha256(
            json.dumps(args, allow_nan=False, sort_keys=True).encode()
        ).hexdigest()
        retry = hashlib.sha256(key.encode()).hexdigest() if key else None
        call_id = uuid4().hex
        with self.connect() as db:
            inserted = db.execute(
                "INSERT INTO calls VALUES(?,?,?,?,'started',NULL,?) ON CONFLICT(retry) DO NOTHING",
                (call_id, retry, operation, digest, datetime.now(UTC).isoformat()),
            )
            if inserted.rowcount:
                return call_id, None
            row = dict(db.execute("SELECT * FROM calls WHERE retry=?", (retry,)).fetchone())
            if row.pop("digest") != digest or row["operation"] != operation:
                raise ValueError("This idempotency key already belongs to a different request.")
            del row["retry"]
            return row["id"], row

    def finish(self, call_id: str, status: str, result: dict):
        ref = next(
            (
                result[k]
                for k in ("job_id", "robot_run_id", "run_id", "receipt_id", "task_id")
                if type(result.get(k)) in (str, int)
            ),
            None,
        )
        with self.connect() as db:
            db.execute(
                "UPDATE calls SET status=?,reference=?,updated=? WHERE id=?",
                (status, ref, datetime.now(UTC).isoformat(), call_id),
            )
            # Unkeyed reads have no replay obligation. Retain only the last per operation.
            db.execute(
                """DELETE FROM calls WHERE retry IS NULL AND status != 'started' AND rowid <
                          (SELECT rowid FROM calls WHERE id=?) AND operation =
                          (SELECT operation FROM calls WHERE id=?)""",
                (call_id, call_id),
            )

    def lookup(self, key: str) -> dict | None:
        if not self.file.exists():
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT id,operation,status,reference FROM calls WHERE retry=?",
                (hashlib.sha256(key.encode()).hexdigest(),),
            ).fetchone()
            return dict(row) if row else None

    def latest(self) -> dict:
        if not self.file.exists():
            return {}
        with self.connect() as db:
            rows = db.execute("""SELECT id,operation,status,reference,updated FROM calls
                              WHERE rowid IN (SELECT MAX(rowid) FROM calls GROUP BY operation)""")
            return {r["operation"]: dict(r) for r in rows}
