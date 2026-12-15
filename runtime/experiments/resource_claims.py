"""Atomic local ownership across processes. Intent persists even if a worker dies."""
from contextlib import contextmanager, closing
import json
import os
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
            db.execute("""CREATE TABLE IF NOT EXISTS owners (
                action TEXT PRIMARY KEY, pid INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS cell_owners (
                resource TEXT PRIMARY KEY, owner TEXT NOT NULL, acquired TEXT DEFAULT CURRENT_TIMESTAMP)""")
            yield db

    @staticmethod
    def _pickup_busy(db, station):
        return bool(station and db.execute("SELECT 1 FROM cell_owners WHERE resource=?",
                                           ("pickup:" + station,)).fetchone())

    def active(self, resource, station=""):
        if not self.path.exists():
            return None
        with self.transaction() as db:
            row = db.execute("""SELECT * FROM claims WHERE status NOT IN ('released', 'aborted')
                       AND (resource=? OR (station<>'' AND station=?))""", (resource, station)).fetchone()
            return dict(row) if row else None

    def busy(self, resource, station=""):
        if self.active(resource, station) is not None:
            return True
        if not self.path.exists():
            return False
        with self.transaction() as db:
            return self._cell_busy(db, resource, station)

    @classmethod
    def _cell_busy(cls, db, resource, station):
        return bool(cls._pickup_busy(db, station) or db.execute(
            "SELECT 1 FROM cell_owners WHERE resource=?", (resource,)).fetchone())

    @staticmethod
    def _running_parent(db, ticket):
        if not ticket:
            return None
        owner = json.dumps([ticket[k] for k in ("run_id", "loop_id", "specimen_id")])
        if not db.execute("""SELECT 1 FROM cell_steps
                WHERE id=? AND owner=? AND operation=? AND status='running'""",
                (ticket["id"], owner, ticket["operation"])).fetchone():
            raise PermissionError("Inactive workcell ticket")
        return owner

    def begin_extension(self, authorization, resources, ticket=None):
        """One durable dispatch per approval. No expiry, restart or retry unlock."""
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS bridge_effects (
                authorization TEXT PRIMARY KEY, status TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            parent = self._running_parent(db, ticket)
            borrowed = set()
            for resource in resources:
                held = db.execute("SELECT owner FROM cell_owners WHERE resource=?", (resource,)).fetchone()
                if held and parent and held[0] == parent and resource in ticket["resources"]:
                    borrowed.add(resource)
                elif held or db.execute("""
                    SELECT 1 FROM claims WHERE status NOT IN ('released','aborted')
                    AND (resource=? OR (station<>'' AND 'pickup:' || station=?))""", (resource, resource)).fetchone():
                    raise PermissionError("Resource occupied")
            if not db.execute("INSERT OR IGNORE INTO bridge_effects(authorization, status) VALUES (?, 'intent')",
                              (authorization,)).rowcount:
                raise PermissionError("Authorization already consumed")
            db.executemany("UPDATE cell_owners SET owner=? WHERE resource=? AND owner=?",
                           [(authorization, r, parent) for r in borrowed])
            db.executemany("INSERT INTO cell_owners(resource,owner) VALUES(?,?)",
                           [(r, authorization) for r in resources if r not in borrowed])
            return borrowed

    def finish_extension(self, authorization, resources, ticket=None, borrowed=()):
        with self.transaction() as db:
            parent = self._running_parent(db, ticket)
            held = {row[0] for row in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (authorization,))}
            if held != set(resources) or not db.execute("""UPDATE bridge_effects SET status='verified'
                    WHERE authorization=? AND status='intent'""", (authorization,)).rowcount:
                raise ValueError("Bridge ownership changed")
            db.executemany("UPDATE cell_owners SET owner=? WHERE resource=? AND owner=?",
                           [(parent, r, authorization) for r in borrowed])
            db.execute("DELETE FROM cell_owners WHERE owner=?", (authorization,))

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
                if old["status"] != "aborted" or not same or old["profile_id"] != binding["printer_profile_id"]:
                    return dict(dispatch=False, task_id=old["task_id"] if same else "",
                                status=old["status"] if same and old["status"] != "intent" else "reconciliation_required")
            if self._cell_busy(db, resource, station) or db.execute("""SELECT 1 FROM claims WHERE status NOT IN ('released','aborted')
                     AND (resource=? OR (station<>'' AND station=?))""", (resource, station)).fetchone():
                return dict(dispatch=False, status="waiting")
            # Only a proven no-send on this same device, revision and plan can be retried.
            if old:
                db.execute("UPDATE claims SET status='intent',updated=CURRENT_TIMESTAMP WHERE action=?", (key,))
                db.execute("UPDATE owners SET pid=? WHERE action=?", (os.getpid(), key))
                return {"dispatch": True, "status": "intent"}
            db.execute("""INSERT INTO claims(action,digest,resource,station,profile_id,revision,status)
                         VALUES (?,?,?,?,?,?,'intent')""",
                       (key, action["digest"], resource, station, binding["printer_profile_id"], str(binding["revision"])))
            db.execute("INSERT INTO owners VALUES (?,?)", (key, os.getpid()))
            return {"dispatch": True, "status": "intent"}

    def record(self, action: dict, receipt: dict) -> None:
        task = str(receipt.get("task_id") or "")
        status = "active" if task else "aborted" if receipt.get("not_dispatched") is True else "reconciliation_required"
        with self.transaction() as db:
            if not db.execute("""UPDATE claims SET task_id=?,status=?,updated=CURRENT_TIMESTAMP
                       WHERE action=? AND digest=? AND status='intent'""",
                       (task, status, action_key(action), action["digest"])).rowcount:
                raise ValueError("No matching dispatch intent")

    def recover(self, action: dict, binding: dict, evidence: dict) -> dict:
        """Local operator recovery only. No tool registration or HTTP override."""
        fields = ("operator", "reason", "terminal_ref", "clearance_ref", "task_id")
        if (any(not isinstance(evidence.get(k), str) or not evidence[k].strip() for k in fields)
                or evidence["terminal_ref"] == evidence["clearance_ref"]
                or evidence.get("terminal") is not True or evidence.get("cleared") is not True
                or evidence.get("resource") != binding["resource"]):
            raise ValueError("Separate terminal and station evidence required")
        key = action_key(action)
        with self.transaction() as db:
            row = db.execute("""SELECT c.*, o.pid FROM claims c JOIN owners o USING(action)
                            WHERE action=? AND digest=? AND resource=? AND profile_id=? AND station=?
                            AND revision=? AND status IN ('intent', 'reconciliation_required')""",
                            (key, action["digest"], binding["resource"], binding["printer_profile_id"],
                             binding.get("station") or "", str(binding["revision"]))).fetchone()
            if not row or row["task_id"]:
                raise ValueError("No matching unresolved dispatch")
            if row["status"] == "intent":
                try:
                    os.kill(row["pid"], 0)
                except ProcessLookupError:
                    pass
                else:
                    raise ValueError("Dispatch owner still active")
            db.execute("""CREATE TABLE IF NOT EXISTS operator_recoveries (
                        action TEXT PRIMARY KEY, evidence TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("INSERT INTO operator_recoveries(action,evidence) VALUES (?,?)",
                       (key, json.dumps({k: evidence[k] for k in fields}, sort_keys=True)))
            db.execute("UPDATE claims SET task_id=?,status='released',updated=CURRENT_TIMESTAMP WHERE action=?",
                       (evidence["task_id"], key))
            return dict(status="released", station_released=True, dispatch=False)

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
            if cleared and evidence.get("reserve_pickup") is True:
                if not row["station"]:
                    return mismatch
                pickup = "pickup:" + row["station"]
                owner = json.dumps([action["run_id"], action["cycle"], action["specimen_id"]])
                db.execute("INSERT OR IGNORE INTO cell_owners(resource,owner) VALUES(?,?)", (pickup, owner))
                if db.execute("SELECT owner FROM cell_owners WHERE resource=?", (pickup,)).fetchone()[0] != owner:
                    return mismatch
            status = "released" if cleared else "terminal"
            db.execute("UPDATE claims SET status=?,updated=CURRENT_TIMESTAMP WHERE action=?", (status, row["action"]))
            return dict(status=status, station_released=cleared)
