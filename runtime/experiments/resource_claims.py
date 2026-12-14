"""Atomic local ownership across processes. Intent persists even if a worker dies."""
from contextlib import contextmanager, closing
import json
from pathlib import Path
import sqlite3


def action_key(action):
    return json.dumps([action[k] for k in ("run_id", "cycle", "specimen_id", "stage", "operation", "attempt")])


class ClaimStore:
    def __init__(self, root: Path):
        self.path = Path(root) / "device_claims.sqlite3"

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS claims (
                action TEXT PRIMARY KEY, digest TEXT, resource TEXT, station TEXT, profile_id TEXT,
                revision TEXT, status TEXT, task_id TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP,
                updated TEXT DEFAULT CURRENT_TIMESTAMP)""")
            yield db

    def active(self, resource, station=""):
        if not self.path.exists():
            return None
        with self.transaction() as db:
            row = db.execute("""SELECT * FROM claims WHERE status NOT IN ('released', 'aborted')
                       AND (resource=? OR (station<>'' AND station=?))""", (resource, station)).fetchone()
            return dict(row) if row else None

    def busy(self, resource, station=""):
        return self.active(resource, station) is not None

    def reserve(self, action: dict, binding: dict) -> dict:
        key = action_key(action)
        resource, station = binding["resource"], binding.get("station") or ""
        if not resource or not action.get("digest"):
            raise ValueError("Missing resource or plan digest")
        with self.transaction() as db:
            old = db.execute("SELECT * FROM claims WHERE action=?", (key,)).fetchone()
            if old:
                same = (old["resource"] == resource and old["digest"] == action["digest"]
                        and old["revision"] == str(binding["revision"]) and old["station"] == station)
                return dict(dispatch=False, task_id=old["task_id"] if same else "",
                            status=old["status"] if same and old["status"] != "intent" else "reconciliation_required")
            if db.execute("""SELECT 1 FROM claims WHERE status NOT IN ('released','aborted')
                     AND (resource=? OR (station<>'' AND station=?))""", (resource, station)).fetchone():
                return dict(dispatch=False, status="waiting")
            db.execute("""INSERT INTO claims(action,digest,resource,station,profile_id,revision,status)
                         VALUES (?,?,?,?,?,?,'intent')""",
                       (key, action["digest"], resource, station, binding["printer_profile_id"], str(binding["revision"])))
            return {"dispatch": True, "status": "intent"}

    def record(self, action: dict, receipt: dict) -> None:
        task = str(receipt.get("task_id") or "")
        status = "active" if task else "aborted" if receipt.get("not_dispatched") is True else "reconciliation_required"
        with self.transaction() as db:
            if not db.execute("""UPDATE claims SET task_id=?,status=?,updated=CURRENT_TIMESTAMP
                       WHERE action=? AND digest=? AND status='intent'""",
                       (task, status, action_key(action), action["digest"])).rowcount:
                raise ValueError("No matching dispatch intent")

    def reconcile(self, action: dict, evidence: dict) -> dict:
        with self.transaction() as db:
            row = db.execute("SELECT * FROM claims WHERE action=? AND digest=? AND resource=?",
                             (action_key(action), action["digest"], evidence["resource"])).fetchone()
            mismatch = dict(status="reconciliation_required", station_released=False)
            if not row or not row["task_id"] or row["task_id"] != str(evidence.get("task_id")):
                return mismatch
            if row["status"] == "released":
                return dict(status="released", station_released=True)
            if row["status"] != "terminal" and evidence.get("terminal") is not True:
                return mismatch
            cleared = evidence.get("cleared") is True
            status = "released" if cleared else "terminal"
            db.execute("UPDATE claims SET status=?,updated=CURRENT_TIMESTAMP WHERE action=?", (status, row["action"]))
            return dict(status=status, station_released=cleared)
