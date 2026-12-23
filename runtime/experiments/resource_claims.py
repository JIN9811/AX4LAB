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
            db.execute("""CREATE TABLE IF NOT EXISTS park_rejections (
                action TEXT PRIMARY KEY, receipt TEXT NOT NULL)""")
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

    @staticmethod
    def _run_ended(db, run_id):
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cell_run_ends'").fetchone()
                    and db.execute("SELECT 1 FROM cell_run_ends WHERE run_id=?", (run_id,)).fetchone())

    def reserve(self, action: dict, binding: dict) -> dict:
        key = action_key(action)
        resource, station = binding["resource"], binding.get("station") or ""
        if not resource or not action.get("digest"):
            raise ValueError("Missing resource or plan digest")
        with self.transaction() as db:
            if self._run_ended(db, action["run_id"]):
                return dict(dispatch=False, status="run_ended")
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
            if status == "reconciliation_required" and receipt.get("park_rejection"):
                # Captured once by dispatch, never supplied by a recovery request.
                db.execute("INSERT INTO park_rejections(action,receipt) VALUES(?,?)",
                           (action_key(action), json.dumps(receipt["park_rejection"], sort_keys=True)))
            if receipt.get("reason"):
                # Keep the reason even if a proven no-send is later retried.
                db.execute("""CREATE TABLE IF NOT EXISTS dispatch_failures (
                    action TEXT, status TEXT, reason TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
                db.execute("INSERT INTO dispatch_failures(action,status,reason) VALUES(?,?,?)",
                           (action_key(action), status, receipt["reason"]))

    def release_idle_park(self, binding, attempt, live):
        """Local allocation cleanup. Never mark the specimen ready or make the action retryable."""
        from datetime import datetime, timezone
        import getpass
        from device_bridges.printer_fleet.monitoring import MqttMonitor

        action = binding["action"]
        if (action["stage"] != "spc" or action["operation"] != "print"
                or not binding["station"] or not attempt["subtask_name"].endswith(".lower-bed")
                or live.get("state") not in {"IDLE", "FINISH", "FINISHED"}
                or live.get("queue_empty") is not True or live.get("queue_total") != 0
                or not (live.get("comparison") == "previous_job"
                        or (live.get("comparison") == "unrelated_job" and live["state"] == "IDLE"
                            and not live.get("observed_task_id")))):
            raise ValueError("No idle observation for the abandoned park on its original printer")
        key = action_key(action)
        with self.transaction() as db:
            row = db.execute("""SELECT o.pid FROM claims c JOIN owners o USING(action)
                WHERE action=? AND digest=? AND resource=? AND station=? AND profile_id=? AND revision=?
                  AND status='reconciliation_required' AND task_id=''
                  AND NOT EXISTS (SELECT 1 FROM park_rejections WHERE action=c.action)""",
                (key, action["digest"], binding["resource"], binding["station"],
                 binding["printer_profile_id"], str(binding["revision"]))).fetchone()
            if not row or self._cell_busy(db, binding["resource"], binding["station"]):
                raise ValueError("Allocation changed or station in use")
            try:
                os.kill(row["pid"], 0)
            except ProcessLookupError:
                pass
            else:
                raise ValueError("Dispatch owner still active")
            observed = datetime.fromisoformat(live["received_at"])
            age = (datetime.now(timezone.utc) - observed).total_seconds()
            if not 0 <= age <= MqttMonitor.MAX_AGE or observed < datetime.fromisoformat(attempt["published_at"]):
                raise ValueError("Expired idle observation")
            evidence = dict(outcome="idle_park_released", operator=getpass.getuser(), dispatch_outcome="unknown",
                            park_attempt=attempt, observation=live, owner_pid=row["pid"])
            self._release(db, key, "", evidence)
        return dict(status="released", station_released=True, dispatch=False, outcome=evidence["outcome"],
                    dispatch_outcome="unknown", station=binding["station"], observation=live)

    @staticmethod
    def _release(db, key, task, evidence):
        db.execute("""CREATE TABLE IF NOT EXISTS operator_recoveries (
                    action TEXT PRIMARY KEY, evidence TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("INSERT INTO operator_recoveries(action,evidence) VALUES (?,?)",
                   (key, json.dumps(evidence, sort_keys=True)))
        db.execute("UPDATE claims SET task_id=?,status='released',updated=CURRENT_TIMESTAMP WHERE action=?",
                   (task, key))

    def recover(self, action: dict, binding: dict, evidence: dict) -> dict:
        """Local operator recovery only. No tool registration or HTTP override."""
        rejected = evidence.get("outcome") == "rejected_before_start"
        fields = ("operator", "reason", "terminal_ref", "clearance_ref",
                  "outcome" if rejected else "task_id")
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
            if self._cell_busy(db, row["resource"], row["station"]):
                raise ValueError("Printer or pickup station in use")
            denial = db.execute("SELECT receipt FROM park_rejections WHERE action=?", (key,)).fetchone()
            if rejected:
                if (not denial or row["status"] != "reconciliation_required"
                        or evidence.get("task_id") is not None
                        or evidence.get("rejection") != json.loads(denial["receipt"])):
                    raise ValueError("No matching recorded printer rejection")
            elif denial:
                raise ValueError("A rejected park cannot be reassigned to a printer job")
            elif evidence.get("outcome") == "observed_park_terminal":
                if row["status"] != "reconciliation_required":
                    raise ValueError("Expected an unresolved park")
                fields += ("outcome", "terminal_state", "observed_at", "park_attempt")
            if row["status"] == "intent":
                try:
                    os.kill(row["pid"], 0)
                except ProcessLookupError:
                    pass
                else:
                    raise ValueError("Dispatch owner still active")
            self._release(db, key, "" if rejected else evidence["task_id"], {k: evidence[k] for k in fields})
            if rejected:
                return dict(status="released", station_released=True, dispatch=False,
                            outcome="rejected_before_start")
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
                if self._run_ended(db, action["run_id"]):
                    return mismatch
                if not row["station"]:
                    return mismatch
                pickup = "pickup:" + row["station"]
                owner = json.dumps([action["run_id"], action["cycle"], action["specimen_id"]])
                db.execute("INSERT OR IGNORE INTO cell_owners(resource,owner) VALUES(?,?)", (pickup, owner))
                if db.execute("SELECT owner FROM cell_owners WHERE resource=?", (pickup,)).fetchone()[0] != owner:
                    return mismatch
            # A completed manual print releases its scheduling slot without
            # recording physical clearance or releasing an experiment pickup.
            finished_print = (action["run_id"] == "operator" and action["stage"] == "manual"
                              and action["operation"] == "publish" and evidence.get("terminal") is True
                              and evidence.get("outcome") == "finished")
            status = "released" if cleared or finished_print else "terminal"
            db.execute("UPDATE claims SET status=?,updated=CURRENT_TIMESTAMP WHERE action=?", (status, row["action"]))
            return dict(status=status, station_released=status == "released")
