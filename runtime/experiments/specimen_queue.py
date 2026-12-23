"""Run-scoped publication journal. Never retry a possibly dispatched start."""
from copy import deepcopy
import json
import time

from pydantic_core import to_jsonable_python

from experiments.resource_claims import ClaimStore
from orchestrator.approval_binding import fingerprint


class PrinterMonitorInterrupted(RuntimeError):
    """A known job lost status updates, not its submission acknowledgement."""


MONITORED = frozenset({"printing", "monitor_interrupted"})


def independent_slot(contract, reserved):
    """Only a pre-agreed design or an unused initial point can overlap a prior job."""
    phase = contract.get("phase")
    if phase == "catalog_request":
        from agents.bo.catalog_search import adaptive
        if adaptive(contract):
            search = contract["optimization"]
            count = search.get("initial_design_size")
            return (search.get("phase") == "initial_design" and type(count) is int and 0 <= reserved < count)
        return True
    if phase in {"fixed_replicate", "orchestrator_defined"}:
        return True
    if phase != "initial_design":
        return False
    domain = contract.get("parameter_space")
    if domain and all(isinstance(v, list) and len(v) == 1 for v in domain.values()):
        return True  # fixed Setup, not an acquisition
    initial = contract.get("initial_design") or {}
    target = initial.get("target")
    if type(target) is not int or reserved >= target:
        return False
    points = initial.get("points") or []
    return any(p.get("status") == "planned" for p in points)


def outstanding_observations(state):
    """Reserved warm-up points are neither measurements nor permission for an extra draw."""
    queue = state.run_metadata.get("specimen_pipeline") or {}
    rows = queue.get("items") or []
    pending = [item["specimen_id"] for item in rows if item.get("status") in {"printing", "ready"}]
    contract = state.run_metadata.get("orchestrator_design_contract") or {}
    if pending and (len(rows) >= queue["limit"] or not independent_slot(contract, len(rows))):
        return pending
    return []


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
        self.plan = deepcopy(plan)
        self.digest = fingerprint(self.plan)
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

    def _verify_accepted(self, row, ordinal):
        obs = row.get("catalog_observation")
        if not obs and not self.plan.get("catalog_assessment"):
            return
        spec = row["spec"]
        if self.plan.get("catalog_search"):
            contract = (row.get("snapshot") or {}).get("orchestrator_design_contract") or {}
            key = self.plan["catalog_search"]["domain"]["parameter"]
            if (not isinstance(obs, dict) or not obs.get("catalog_search_id")
                    or obs["catalog_search_id"] != (contract.get("optimization") or {}).get("search_id")
                    or contract.get("catalog_domain") != self.plan["catalog_search"]["domain"]
                    or contract.get("cycle_index") != ordinal or obs.get("variable") != key
                    or obs.get("value") != spec["geometry_request"]["parameters"][key]
                    or obs.get("parameters") != spec["geometry_request"]["parameters"]
                    or row.get("design") != {key: obs["value"]}):
                raise ValueError("Accepted result does not match its catalog search slot")
        # An interrupted controller can restore this row before the next test.
        # Check it on both paths so a late or compacted report never commits.
        if (not isinstance(obs, dict)
                or obs.get("digest") != fingerprint({k: v for k, v in obs.items() if k != "digest"})
                or [obs.get("run_id"), obs.get("experiment_id")] != json.loads(self.key)
                or obs.get("ordinal") != ordinal or obs.get("specimen_id") != spec.get("specimen_id")
                or obs.get("request_sha256") != spec.get("candidate_fingerprint")
                or obs.get("geometry_request") != spec.get("geometry_request")
                or obs.get("stl_sha256") != (((spec.get("geometry_receipt") or {}).get("artifacts") or {}).get("stl") or {}).get("sha256")):
            raise ValueError("Missing or inconsistent catalog observation for this queue entry")

    def _verify_catalog_slot(self, spec, ordinal):
        if self.plan.get("catalog_search"):
            from workspaces.design.engine import request_sha256
            from workspaces.design.setup_domain import family_hash
            from math import isfinite

            domain = self.plan["catalog_search"]["domain"]
            request = spec.get("geometry_request") or {}
            key = domain["parameter"]
            value = (request.get("parameters") or {}).get(key)
            if (not 1 <= ordinal <= self.plan["limit"]
                    or spec.get("source_fingerprint") != domain["provider_sha256"]
                    or type(value) not in (float, int) or not isfinite(value)
                    or not domain["bounds"][0] <= value <= domain["bounds"][1]
                    or family_hash(request, key) != domain["family_sha256"]
                    or request_sha256(request) != spec.get("candidate_fingerprint")):
                raise ValueError("Catalog slot differs from the reviewed search domain")
            return
        if "specimen_series_sha256" not in self.plan:
            return
        from workspaces.design.engine import request_sha256
        from workspaces.design.profile_reference import profile_reference

        slots = self.plan.get("specimen_slots") or []
        if (not 1 <= ordinal <= self.plan["limit"] or len(slots) != self.plan["limit"]
                or not isinstance(spec.get("geometry_request"), dict)):
            raise ValueError("Missing reviewed catalog slot")
        slot = slots[ordinal - 1]
        if (slot.get("ordinal") != ordinal
                or slot.get("source_fingerprint") != spec.get("source_fingerprint")
                or profile_reference(slot) != profile_reference(spec)
                or slot.get("request_sha256") != spec.get("candidate_fingerprint")
                or slot.get("request_sha256") != request_sha256(spec["geometry_request"])):
            raise ValueError("The reviewed catalog design or provider changed before dispatch")

    def rows(self, db=None):
        if fingerprint(self.plan) != self.digest:
            raise ValueError("Reviewed plan changed after queue registration")
        if db is None:
            with self.transaction() as connection:
                return self.rows(connection)
        result = []
        for r in db.execute("SELECT * FROM specimen_pipeline WHERE series=? ORDER BY ordinal", (self.key,)):
            if r["revision"] != self.digest:
                raise ValueError("Review changed while a queue was registered")
            result.append(dict(json.loads(r["body"]), n=r["ordinal"], status=r["status"], changed=r["changed"]))
            self._verify_catalog_slot(result[-1]["spec"], r["ordinal"])
            if r["status"] == "accepted":
                self._verify_accepted(result[-1], r["ordinal"])
            if (r["ordinal"] != len(result) or r["specimen"] != result[-1]["spec"].get("specimen_id")
                    or r["printer"] != result[-1]["route"].get("printer")):
                raise ValueError("Queue journal entry and reservation differ")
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
            self._verify_catalog_slot(spec, len(rows)+1)
            if self.plan.get("catalog_search"):
                search = self.plan["catalog_search"]
                key = search["domain"]["parameter"]
                if (not optimized or design != {key: spec["geometry_request"]["parameters"][key]}
                        or (active and len(rows) >= search["initial_design_size"])):
                    raise ValueError("A catalog acquisition must follow all reserved measurements")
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
            rows = self.rows(db)
            if type(n) is not int or not 1 <= n <= len(rows) or rows[n-1]["n"] != n:
                raise ValueError("Invalid queue ordinal")
            row = rows[n-1]
            if row["status"] not in previous:
                raise RuntimeError("Queue transition already consumed")
            if status == "accepted":
                # Commit the actual test order in the same transaction as release.
                updates["accepted_order"] = 1 + sum(item["status"] == "accepted" for item in rows)
            for key in ("n","status","changed"):
                row.pop(key)
            row.update(updates)
            self._verify_catalog_slot(row["spec"], n)
            if status == "accepted":
                self._verify_accepted(row, n)
            db.execute("UPDATE specimen_pipeline SET body=?, status=?, changed=? WHERE series=? AND ordinal=?",
                       (json.dumps(to_jsonable_python(row), allow_nan=False),status,time.time(),self.key,n))
