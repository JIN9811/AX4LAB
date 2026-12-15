"""Run-scoped publication journal. Never retry a possibly dispatched start."""
import json
import time

from pydantic_core import to_jsonable_python

from experiments.resource_claims import ClaimStore
from orchestrator.approval_binding import fingerprint


class PrinterMonitorInterrupted(RuntimeError):
    """A known job lost status updates, not its submission acknowledgement."""


MONITORED = frozenset({"printing", "monitor_interrupted"})


def publication_allowed(root, action, printer):
    """Fence a queued start at the final dispatch gate, including while slicing."""
    with ClaimStore(root).transaction() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='specimen_pipeline'").fetchone():
            return True
        rows = db.execute("""SELECT ordinal,specimen,printer,status FROM specimen_pipeline
                             WHERE json_extract(series,'$[0]')=?""", (action["run_id"],)).fetchall()
        if not rows:
            return True
        return (all(row["status"] in {"printing", "ready", "accepted", "sending"} for row in rows)
                and [(row["ordinal"],row["specimen"],row["printer"]) for row in rows if row["status"] == "sending"]
                == [(action["cycle"] + 1, action["specimen_id"], printer)])


class Queue(ClaimStore):
    def __init__(self, root, state, plan):
        super().__init__(root)
        self.key = json.dumps([state.run_id, state.experiment_id])
        self.plan = plan
        self.digest = fingerprint(plan)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS specimen_pipeline(
                series TEXT, ordinal INTEGER, revision TEXT NOT NULL, specimen TEXT, printer TEXT,
                status TEXT NOT NULL, body TEXT NOT NULL, changed REAL NOT NULL,
                PRIMARY KEY(series, ordinal), UNIQUE(series,specimen))""")
            db.execute("""CREATE TABLE IF NOT EXISTS printer_preflight(
                series TEXT PRIMARY KEY, revision TEXT, ordinal INTEGER, intent TEXT)""")

    def wait_for_printer(self, ordinal, context):
        """Record a pre-reservation wait, never infer one from an empty journal."""
        with self.transaction() as db:
            rows = self.rows(db)
            if (ordinal != len(rows) + 1 or ordinal > self.plan["limit"]
                    or any(r["status"] != "accepted" for r in rows)):
                raise RuntimeError("Queue changed before printer wait")
            db.execute("INSERT OR REPLACE INTO printer_preflight VALUES(?,?,?,?)",
                       (self.key, self.digest, ordinal, fingerprint(context)))

    def awaiting_printer(self, db, rows, context):
        n = len(rows) + 1
        return (n <= self.plan["limit"] and context.get("phase") == "printer_preflight"
                and context.get("cycle_index") == n and context.get("total_cycles") == self.plan["limit"]
                and all(r["status"] == "accepted" for r in rows)
                and db.execute("""SELECT 1 FROM printer_preflight
                          WHERE series=? AND revision=? AND ordinal=? AND intent=?""",
                          (self.key, self.digest, n, fingerprint(context))).fetchone() is not None)

    def rows(self, db=None):
        if db is None:
            with self.transaction() as connection:
                return self.rows(connection)
        result = []
        for r in db.execute("SELECT * FROM specimen_pipeline WHERE series=? ORDER BY ordinal", (self.key,)):
            if r["revision"] != self.digest:
                raise ValueError("Review changed while a queue was registered")
            result.append(dict(json.loads(r["body"]), n=r["ordinal"], status=r["status"], changed=r["changed"]))
        return result

    def reserve(self, spec, route, design, *, optimized=True):
        body = dict(spec=spec, route=route, design=design)
        with self.transaction() as db:
            rows = self.rows(db)
            active = [r for r in rows if r["status"] != "accepted"]
            if (len(rows) >= self.plan["limit"] or len(active) >= self.plan["width"]
                    or route not in self.plan["routes"] or not spec.get("specimen_id")
                    or any(r["status"] not in ("printing","ready") or
                           r["route"]["station"] == route["station"] or
                           r["route"]["printer"] == route["printer"] for r in active)):
                raise RuntimeError("No free reviewed queue slot")
            if any(r["spec"]["specimen_id"] == spec["specimen_id"] for r in rows):
                raise ValueError("Specimen identity already registered")
            if optimized and design and any(r["design"] == design for r in rows):
                raise ValueError("The candidate is already pending or tested")
            db.execute("DELETE FROM printer_preflight WHERE series=?", (self.key,))
            db.execute("INSERT INTO specimen_pipeline VALUES(?,?,?,?,?,?,?,?)",
                       (self.key,len(rows)+1,self.digest,spec["specimen_id"],route["printer"],"sending",
                        json.dumps(to_jsonable_python(body), allow_nan=False),time.time()))

    def move(self, n, status, *, resume=False, **updates):
        previous = {"printing":{"sending"}, "ready":MONITORED, "waiting_approval":{"testing"},
                    "monitor_interrupted":MONITORED, "reconciliation_required":MONITORED,
                    "waiting_input":{"sending"}, "sending":{"waiting_input"},
                    "testing":{"waiting_approval" if resume else "ready"}, "accepted":{"testing"}}[status]
        with self.transaction() as db:
            row = self.rows(db)[n-1]
            if row["status"] not in previous:
                raise RuntimeError("Queue transition already consumed")
            for key in ("n","status","changed"):
                row.pop(key)
            row.update(updates)
            db.execute("UPDATE specimen_pipeline SET body=?, status=?, changed=? WHERE series=? AND ordinal=?",
                       (json.dumps(to_jsonable_python(row), allow_nan=False),status,time.time(),self.key,n))
