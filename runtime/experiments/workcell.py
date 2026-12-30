"""Physical handoff ownership; planning never issues device commands."""
from contextlib import closing
import json
from uuid import uuid4
import sqlite3

from experiments.device_selection import RS_VARIANTS
from experiments.resource_claims import ClaimStore
from utils.utm_clear_cycle import current_clear, matches, scope, motion_verified


WEIGH_ROUTES = {
    f"printer-scale-{via}utm-{side}": f"printer_{side}"
    for side in ("left", "right")
    for via in ("", "table-x-", "table-y-")
}
ROUTES = {**WEIGH_ROUTES, "mtc_workcell_transfer": "table"}


class Busy(RuntimeError):
    """No physical call is permitted for this request."""


def route(snapshot, root):
    """Reachable edges under saved policy, not guesses about measured occupancy."""
    roles = snapshot["roles"]
    printer = roles["printer"]
    robot, press = roles["robot"]["selected"], roles["utm"]["selected"]
    rs = robot in RS_VARIANTS
    reasons, routes = [], []
    reserved = Workcell(root).occupied()
    if not robot:
        reasons.append("ROBOT_NOT_ASSIGNED")
    if not press:
        reasons.append("UTM_NOT_ASSIGNED")
    if not roles["robot"].get("policy_matches", True):
        reasons.append("ROBOT_PROFILE_MISMATCH")
    for p in printer["options"]:
        pid, station = p["profile_id"], p.get("station")
        if (not station or not p.get("enabled") or not p.get("verified") or p.get("read_only")
                or pid not in printer["allowed"] or printer["policy"] not in {"auto", "fixed"}
                or printer["policy"] == "fixed" and pid != printer["selected"]):
            continue
        if rs and station not in ROUTES.values():
            continue
        routes.append(dict(printer=pid, source=station, target="utm_platen",
                           occupied=station in reserved))
    if not routes:
        reasons.append("NO_VERIFIED_PICKUP")
    elif all(r["occupied"] for r in routes):
        reasons.append("PICKUP_OCCUPIED")
    if "utm_platen" in reserved:
        reasons.append("FIXTURE_RESERVED")
    if rs:
        reasons.extend(["CHECK_TRANSFER_REVISION_AND_FIT", "RS_CLEARANCE_TASK_REQUIRED"])
    return dict(routes=routes, occupied=reserved, reasons=reasons, dispatch_allowed=False,
                clearance=dict(source="utm_platen", target="disposal",
                               status="unsupported" if rs or not robot else "requires_verification"))


def _identity(state):
    identity = scope(state)
    if not identity["run_id"] or not identity["specimen_id"]:
        raise Busy("SPECIMEN_IDENTITY_REQUIRED")
    return json.dumps(list(identity.values())), identity


def _pins(state):
    spec = state.current_experiment_spec
    pinned = spec.get("experiment_devices") or {}
    robot = pinned.get("robot", spec.get("lerobot_profile_id") or spec.get("robot_profile_id"))
    press = pinned.get("utm", spec.get("equipment_profile_id"))
    return robot, press


def _pickup(state, robot):
    assignment = (state.run_metadata.get("specimen_result") or {}).get("device_assignment") or {}
    if not assignment:
        return ""
    action = assignment.get("action") or {}
    if (action.get("run_id") != state.run_id or action.get("cycle") != state.loop_count or
            action.get("specimen_id") != scope(state)["specimen_id"]):
        raise Busy("PICKUP_IDENTITY_MISMATCH")
    station = assignment.get("station")
    if not station:
        raise Busy("PICKUP_STATION_REQUIRED")
    if robot in RS_VARIANTS:
        task = state.current_experiment_spec.get("mtc_task") or {}
        if not isinstance(task, dict) or ROUTES.get(task.get("task_id")) != station:
            raise Busy("PICKUP_ROUTE_MISMATCH")
    return station


class Workcell(ClaimStore):
    """One shared platen. Durable holds survive process death and ambiguous replies."""

    @staticmethod
    def _schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS cell_steps (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, operation TEXT NOT NULL,
            status TEXT NOT NULL, session TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, ended TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS cell_owner_history ON cell_steps(owner, operation)")

    @staticmethod
    def _owned(db, rid):
        # Physical sessions, extension leases and manual jobs can coexist.
        # Match the complete first JSON element, never a run-name prefix.
        groups = {}
        for resource, owner in db.execute("SELECT resource, owner FROM cell_owners ORDER BY resource"):
            if owner.startswith("["):
                key = json.loads(owner)
                if isinstance(key, list) and len(key) == 3 and key[0] == rid:
                    groups.setdefault(owner, []).append(resource)
        return groups

    def request_close(self, rid, reason, binding):
        """Freeze new reservations, not the callback completing an existing action."""
        if not rid or rid == "operator" or reason not in {"abandoned", "failed", "stopped"}:
            raise ValueError("Expected a terminal experiment")
        if not self.path.exists():
            return
        with self.transaction() as db:
            if not self._owned(db, rid) and not self._printer_actions(db, rid):
                return
            db.execute("""CREATE TABLE IF NOT EXISTS cell_run_ends (
                run_id TEXT PRIMARY KEY, reason TEXT NOT NULL, binding TEXT NOT NULL,
                requested TEXT DEFAULT CURRENT_TIMESTAMP, released TEXT, receipt TEXT)""")
            db.execute("""INSERT OR IGNORE INTO cell_run_ends(run_id, reason, binding)
                          VALUES (?,?,?)""", (rid, reason, json.dumps(binding, allow_nan=False)))

    @staticmethod
    def _printer_actions(db, rid):
        return [dict(row) for row in db.execute(
            "SELECT action,task_id,status,station,profile_id,resource,revision,digest FROM claims WHERE status NOT IN ('aborted','released')")
            if json.loads(row["action"])[0] == rid]

    def closures(self, *, pending=False):
        if not self.path.is_file():
            return {}
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cell_run_ends'").fetchone():
                return {}
            suffix = " WHERE released IS NULL" if pending else ""
            return {rid: json.loads(body) for rid, body in db.execute("SELECT run_id,binding FROM cell_run_ends" + suffix)}

    @staticmethod
    def _steps(db, owner):
        return [dict(row) for row in db.execute(
            """SELECT id,operation,status,session,ended FROM cell_steps
               WHERE owner=? AND status NOT IN ('completed','superseded','refused') ORDER BY rowid""", (owner,))]

    def close_if_idle(self, rid, confirmations=None):
        """Release only this run's allocations. Keep every physical outcome unchanged."""
        confirmations = confirmations or {}
        with self.transaction() as db:
            self._schema(db)
            if not self._run_ended(db, rid):
                return
            row = db.execute("SELECT reason,receipt FROM cell_run_ends WHERE run_id=?", (rid,)).fetchone()
            if row["receipt"]:
                return json.loads(row["receipt"])
            if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_actions'").fetchone()
                    and db.execute("SELECT 1 FROM manual_actions").fetchone()):
                return
            groups = self._owned(db, rid)
            unresolved = []
            for owner in groups:
                if db.execute("SELECT 1 FROM cell_steps WHERE owner=? AND (status='running' OR ended IS NULL)",
                              (owner,)).fetchone():
                    return
                for step in self._steps(db, owner):
                    proof = confirmations.get(step["id"]) or {}
                    if (step["status"] not in ("unknown", "waiting") or proof.get("owner") != owner
                            or proof.get("step") != step or not proof.get("terminal")):
                        return
                    unresolved.append(proof)
            jobs = self._printer_actions(db, rid)
            if any(job["status"] != "terminal" or not job["task_id"] for job in jobs):
                return
            result = dict(run_id=rid, reason=row["reason"], resources=sorted(r for g in groups.values() for r in g),
                          terminal_evidence=unresolved, printer_jobs=jobs, actuation_performed=False)
            db.executemany("DELETE FROM cell_owners WHERE owner=?", [(owner,) for owner in groups])
            # Only already terminal printer jobs. No bed-clear, placement or success is recorded.
            db.executemany("""UPDATE claims SET status='released',updated=CURRENT_TIMESTAMP
                               WHERE action=? AND status='terminal'""", [(job["action"],) for job in jobs])
            db.execute("UPDATE cell_run_ends SET released=CURRENT_TIMESTAMP,receipt=? WHERE run_id=?",
                       (json.dumps(result, allow_nan=False), rid))
            return result

    def occupied(self):
        if not self.path.exists():
            return []
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            held = set()
            if "cell_owners" in tables:
                held.update(r[0] for r in db.execute("SELECT resource FROM cell_owners"))
            if "claims" in tables:
                held.update(r[0] for r in db.execute(
                    "SELECT station FROM claims WHERE station<>'' AND status NOT IN ('released','aborted')"))
        return sorted(key.removeprefix("pickup:") for key in held)

    def check_manual_entry(self, action, *, state=None, handoff=None):
        """Preflight existing operator commands. Never take or release a graph ticket."""
        if action not in {"lerobot.rollout.start", "lerobot.replay.start", "lerobot.record.start",
                          "lerobot.teleoperate.start", "lerobot.manipulation.start",
                          "equipment.pyautogui.run"} or not self.path.exists():
            return
        with self.transaction() as db:
            holds = dict(db.execute("SELECT resource,owner FROM cell_owners"))
        self._check_manual_holds(holds, action, state, handoff)

    @staticmethod
    def _check_manual_holds(holds, action, state, handoff):
        prefix = "utm:" if action == "equipment.pyautogui.run" else "robot:"
        owners = {v for k, v in holds.items() if k == "utm_platen" or k.startswith(prefix)}
        if not owners:
            return
        if action == "lerobot.teleoperate.start" and handoff and state is not None:
            owner, identity = _identity(state)
            if (owners == {owner} and handoff.get("status") == "pending_operator_teleop_handoff"
                    and handoff.get("run_id") == identity["run_id"]
                    and handoff.get("cycle_index") == identity["loop_id"]
                    and handoff.get("specimen_id") == identity["specimen_id"]):
                return
        raise Busy("WORKCELL_OCCUPIED")

    def begin_manual(self, action, *, state=None, handoff=None):
        """Reserve before sending. A pinned handoff retains the parent graph's hold."""
        key = "manual:" + uuid4().hex
        with self.transaction() as db:
            holds = dict(db.execute("SELECT resource,owner FROM cell_owners"))
            self._check_manual_holds(holds, action, state, handoff)
            db.execute("""CREATE TABLE IF NOT EXISTS manual_actions (
                owner TEXT PRIMARY KEY, action TEXT NOT NULL, session TEXT NOT NULL DEFAULT '',
                created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            if db.execute("SELECT 1 FROM manual_actions").fetchone():
                raise Busy("WORKCELL_OCCUPIED")
            if "utm_platen" not in holds:
                db.execute("INSERT INTO cell_owners(resource,owner) VALUES('utm_platen',?)", (key,))
            db.execute("INSERT INTO manual_actions(owner,action) VALUES(?,?)", (key, action))
        return key

    def pending_mtc_run(self):
        """Return only the physical run that owns the manual reservation."""
        if not self.path.exists():
            return ""
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_actions'").fetchone():
                return ""
            row = db.execute("SELECT session FROM manual_actions WHERE action='rs.run.start'").fetchone()
            return row[0] if row else ""

    def settle_idle_mtc(self, run, status):
        """Settle a finished job only after the physical console reports idle and ready."""
        backend = status.get("backend") or {}
        if (run.get("execution_target") != "physical" or run.get("status") != "FAILED"
                or not run.get("id") or "active_run" not in status or status["active_run"] is not None
                or backend.get("ready") is not True or backend.get("busy") is not False
                or backend.get("unresolved") is not False or backend.get("recovery_required") is not False
                or (backend.get("execution_recovery") or {}).get("state") != "ready"):
            return False
        with self.transaction() as db:
            row = db.execute("SELECT owner FROM manual_actions WHERE action='rs.run.start' AND session=?",
                             (run["id"],)).fetchone()
            return bool(row and self._release_manual(db, row[0]))

    def begin_mtc_recovery(self):
        """Serialize no-motion reconciliation, including for a failed manual task."""
        try:
            return self.begin_manual("rs.mtc.recover"), ""
        except Busy:
            # Keep the original resource and session reserved during the check.
            # No graph, motor-recovery attempt or unacknowledged start qualifies.
            with self.transaction() as db:
                holds = dict(db.execute("SELECT resource,owner FROM cell_owners"))
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_actions'").fetchone():
                    raise
                rows = db.execute("SELECT owner,action,session FROM manual_actions").fetchall()
                if len(rows) != 1:
                    raise
                owner, action, session = rows[0]
                if (action != "rs.run.start" or not session or holds != {"utm_platen": owner}):
                    raise
                db.execute("UPDATE manual_actions SET action='rs.mtc.recover' WHERE owner=?", (owner,))
                return owner, session

    def finish_mtc_recovery(self, owner, session, *, reconciled):
        """Never turn an unsuccessful reconciliation into a successful run."""
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM manual_actions WHERE owner=? AND session=? "
                              "AND action='rs.mtc.recover'", (owner, session)).fetchone():
                return False
            if session and not reconciled:
                db.execute("UPDATE manual_actions SET action='rs.run.start' WHERE owner=?", (owner,))
                return False
            return self._release_manual(db, owner)

    def begin_support(self, state, service):
        """Reserve a software-only restore for the existing measurement owner."""
        if service not in ("workcell", "tasks", "vision") or not state.is_paused:
            raise Busy("UNSUPPORTED_RESUME_SERVICE")
        return self._reserve_held_owner(state, service, state.run_metadata.get("workcell") or {})

    def reserve_hold_recovery(self, state, measured):
        """Exclusive reservation, without releasing any existing physical resources."""
        if not state.is_paused or state.mode.value != "live" or state.run_metadata.get("mtc_clear_execution"):
            raise Busy("HOLD_RECOVERY_UNAVAILABLE")
        return self._reserve_held_owner(state, "recover_hold", measured)

    def reserve_link_preparation(self, state):
        """Hold only the parent ticket while MAN calls the existing CAN port API."""
        ticket = state.run_metadata.get("workcell") or {}
        if not state.is_paused or state.mode.value != "live":
            raise Busy("RUN_NOT_HELD")
        return self._reserve_held_owner(state, "can", ticket)

    def _reserve_held_owner(self, state, service, ticket):
        owner, _ = _identity(state)
        key = "support:" + uuid4().hex
        with self.transaction() as db:
            self._schema(db)
            holds = dict(db.execute("SELECT resource,owner FROM cell_owners"))
            if self._run_ended(db, state.run_id):
                raise Busy("WORKCELL_RUN_ENDED")
            last = db.execute("SELECT id,operation,status FROM cell_steps WHERE owner=? ORDER BY rowid DESC LIMIT 1",
                              (owner,)).fetchone()
            robots = {v for k,v in holds.items() if k.startswith("robot:")}
            expected = ("measure", "completed")
            if service == "can":
                # An ended step can retain its resources even if its physical
                # outcome is unknown. A link request never settles that step.
                expected = (ticket.get("operation"), ticket.get("status"))
                robot, _ = _pins(state)
                if (robot not in RS_VARIANTS or holds.get("robot:" + robot) != owner
                        or expected[1] not in {"completed","unknown","refused","waiting"}
                        or db.execute("SELECT 1 FROM cell_steps WHERE owner=? AND "
                                      "(ended IS NULL OR status='running')", (owner,)).fetchone()):
                    raise Busy("WORKCELL_OWNER_CHANGED")
            if (holds.get("utm_platen") != owner or robots != {owner} or not matches(state, ticket)
                    or not last or tuple(last) != (ticket.get("id"), *expected)
                    or (ticket.get("operation"),ticket.get("status")) != expected):
                raise Busy("MEASUREMENT_OWNER_CHANGED")
            db.execute("""CREATE TABLE IF NOT EXISTS manual_actions (
                owner TEXT PRIMARY KEY, action TEXT NOT NULL, session TEXT NOT NULL DEFAULT '',
                created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            if db.execute("SELECT 1 FROM manual_actions").fetchone():
                raise Busy("WORKCELL_OCCUPIED")
            db.execute("INSERT INTO manual_actions(owner,action) VALUES(?,?)", (key, "rs.support." + service))
        return key

    @staticmethod
    def _release_manual(db, key):
        db.execute("DELETE FROM cell_owners WHERE owner=?", (key,))
        return bool(db.execute("DELETE FROM manual_actions WHERE owner=?", (key,)).rowcount)

    def record_manual(self, key, result, *, synchronous=False):
        if not key or not isinstance(result, dict):
            return False
        with self.transaction() as db:
            row = db.execute("SELECT * FROM manual_actions WHERE owner=?", (key,)).fetchone()
            if not row:
                return False
            action = row["action"]
            if result.get("failure_code") in ("RS_PLANNING_STARTUP_REJECTED", "RS_FEEDBACK_ONLY"):
                # A failed MAN launch can leave only a feedback reader. Settle
                # its own service ticket, never a robot job or an experiment.
                proof = result.get("startup_failure")
                # A retained reader can predate a GUI retry. The synchronous
                # feedback-only result is scoped to this start attempt.
                start = "attempt_started" if result["failure_code"] == "RS_FEEDBACK_ONLY" else "owner_started"
                if (action != "rs.service.start" or not synchronous or row["session"]
                        or set(result) != {"failure_code","service","success","outcome","message","startup_failure"}
                        or result["success"] is not False or result["service"] != "planning"
                        or result["outcome"] != "startup_failed" or not isinstance(proof, dict)
                        or proof.get("feedback_only") is not True or proof.get("container_running") is not False
                        or type(proof.get("controller_pid")) is not int or proof["controller_pid"] < 2
                        or any(type(proof.get(k)) not in (int, float) for k in (start, "failed_at"))
                        or dict(db.execute("SELECT resource,owner FROM cell_owners")) != {"utm_platen":key}):
                    return False
                created = db.execute("SELECT unixepoch(?)", (row["created"],)).fetchone()[0]
                if created is None or not created <= proof[start] <= proof["failed_at"]:
                    return False
                return self._release_manual(db, key)
            trace = result.get("step_trace") or []
            if (not result.get("session_id") and result.get("ok") is False
                    and result.get("status") == "blocked" and len(trace) == 1
                    and isinstance(trace[0], dict) and trace[0].get("step") == "PRECHECK"
                    and trace[0].get("status") == "blocked" and result.get("failure_code") in {
                        "LEROBOT_DEVICE_PORT_REQUIRED", "PYAUTOGUI_BRIDGE_DISABLED",
                        "PYAUTOGUI_LIVE_EXECUTION_BLOCKED", "PYAUTOGUI_BRIDGE_URL_REQUIRED",
                        "PYAUTOGUI_TOKEN_REQUIRED"}):
                return self._release_manual(db, key)
            if action == "lerobot.manipulation.start":
                if (result.get("completion_status") == "not_started" and result.get("status") == "blocked"
                        or result.get("execution_policy_mode") == "preflight_only" and result.get("actuation_performed") is False):
                    return self._release_manual(db, key)
                if result.get("workflow") == "rollout":
                    action = "lerobot.rollout.start"
                    db.execute("UPDATE manual_actions SET action=? WHERE owner=?", (action, key))
                elif result.get("workflow") == "saved_mtc":
                    proof = result.get("execution_evidence") or {}
                    if (result.get("robot_run_id") and result["robot_run_id"] == proof.get("robot_run_id")
                            and proof.get("observed") is True and _confirmed_manual(result)):
                        return self._release_manual(db, key)
            if result.get("not_dispatched") is True or (synchronous and _confirmed_manual(result)):
                return self._release_manual(db, key)
            session = _manual_session(action, result)
            if session and not row["session"]:
                db.execute("UPDATE manual_actions SET session=? WHERE owner=?", (session, key))
            return self._settle(db, action, result)

    def observe_manual(self, action, result):
        if not self.path.exists() or not isinstance(result, dict):
            return False
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_actions'").fetchone():
                return False
            return self._settle(db, action, result)

    def _settle(self, db, action, result):
        start = action.rsplit(".", 1)[0] + ".start"
        session = _manual_session(start, result)
        if not session or not _terminal_manual(start, result):
            return False
        row = db.execute("SELECT owner FROM manual_actions WHERE action=? AND session=?",
                         (start, session)).fetchone()
        return bool(row and self._release_manual(db, row["owner"]))

    def begin(self, state, stage, *, recheck_session=""):
        owner, identity = _identity(state)
        robot, press = _pins(state)
        if stage not in ("manipulation", "equipment"):
            raise ValueError("Unknown physical stage")
        op = "measure" if stage == "equipment" else "remove" if current_clear(state) else "transfer"
        session = current_clear(state).get("session_id") if op == "remove" else ""
        if op == "remove" and not session:
            raise Busy("CLEARANCE_SESSION_REQUIRED")
        station = _pickup(state, robot) if op == "transfer" else ""
        if op == "remove" and robot in RS_VARIANTS:
            from experiments.removal import authorized
            if not authorized(state):
                raise Busy("RS_CLEARANCE_TASK_REQUIRED")
        resources = {"utm_platen"}
        scale = state.current_experiment_spec.get("cas_scale") or {}
        if scale.get("profile_id"):
            resources.add("scale:" + scale["profile_id"])
        if press:
            resources.add("utm:" + press)
        if robot:
            resources.add("robot:" + robot)
        if station:
            resources.add("pickup:" + station)
        step_id = uuid4().hex
        with self.transaction() as db:
            self._schema(db)
            if self._run_ended(db, state.run_id):
                raise Busy("WORKCELL_RUN_ENDED")
            holds = dict(db.execute("SELECT resource, owner FROM cell_owners"))
            if (db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_actions'").fetchone()
                    and db.execute("SELECT 1 FROM manual_actions").fetchone()):
                raise Busy("WORKCELL_OCCUPIED")
            if any(holds.get(key, owner) != owner for key in resources):
                raise Busy("WORKCELL_OCCUPIED")
            for key, who in holds.items():
                if who == owner and key not in resources and not key.startswith("pickup:"):
                    raise Busy("WORKCELL_BINDING_CHANGED")
            if station:
                rows = db.execute("""SELECT action FROM claims WHERE station=?
                    AND status NOT IN ('released','aborted')""", (station,))
                if any(json.loads(row[0])[:3] != list(identity.values()) for row in rows):
                    raise Busy("PICKUP_OCCUPIED")
            review = None
            if op == "remove":
                from agents.manipulation.scene_attempt import active
                from experiments import task_admission
                refused = task_admission.active(state)
                review = active(state)
                if refused is not None:
                    # The console declined this start. Reconcile only the last
                    # entry, atomically with the first real start for this task.
                    review = refused
                    if (recheck_session or review["status"] != "confirmed"
                            or session != review["retry_session"] or session == review["session"]
                            or sorted(resources) != review["resources"] or any(holds.get(r) != owner for r in resources)
                            or review["prior_status"] not in ("refused", "unknown")
                            or not db.execute("""UPDATE cell_steps SET status='refused' WHERE owner=?
                               AND id=? AND operation='remove' AND session=? AND status=?
                               AND ended IS NOT NULL AND rowid=(SELECT MAX(rowid) FROM cell_steps WHERE owner=?)""",
                               (owner,review["step"],review["session"],review["prior_status"],owner)).rowcount):
                        raise Busy("RECONCILIATION_REQUIRED")
                elif review is not None:
                    if (not review.get("platen_return_review") or review["status"] != "confirmed" or recheck_session
                            or session != review["retry_session"] or review["session"] == session
                            or sorted(resources) != review["resources"] or any(holds.get(r) != owner for r in resources)
                            or not db.execute("""UPDATE cell_steps SET status='superseded' WHERE owner=?
                               AND id=? AND operation='remove' AND session=? AND status='unknown'
                               AND ended IS NOT NULL AND rowid=(SELECT MAX(rowid) FROM cell_steps WHERE owner=?)""",
                               (owner,review["step"],review["session"],owner)).rowcount):
                        raise Busy("RECONCILIATION_REQUIRED")
            if op == 'transfer':
                from agents.manipulation.scene_attempt import active
                from agents.manipulation.terminal_receipt import active as terminal_status
                review = active(state) or terminal_status(state)
                if review is not None:
                    # Atomic with the replacement intent. Keep every resource and both step IDs.
                    if (review.get('platen_return_review') or review['status'] != 'confirmed' or sorted(resources) != review['resources']
                            or any(holds.get(r) != owner for r in resources) or recheck_session
                            or not db.execute("""UPDATE cell_steps SET status='superseded' WHERE owner=?
                                   AND id=? AND operation='transfer' AND session=? AND status='unknown'
                                   AND ended IS NOT NULL AND rowid=(SELECT MAX(rowid) FROM cell_steps WHERE owner=?)""",
                                   (owner,review['step'],review['session'],owner)).rowcount):
                        raise Busy("RECONCILIATION_REQUIRED")
            if recheck_session and op in {"transfer", "measure"}:
                # Only the matching failed entry / pending startup is superseded.
                # Keep ownership. A crash after this transaction leaves a running hold.
                pending = "waiting" if op == "transfer" else "unknown"
                db.execute("""UPDATE cell_steps SET status='superseded' WHERE owner=?
                           AND operation=? AND status=? AND session=?
                           AND rowid=(SELECT MAX(rowid) FROM cell_steps WHERE owner=?)""",
                           (owner, op, pending, recheck_session, owner))
            if db.execute("""SELECT 1 FROM cell_steps WHERE owner=? AND
                    (status IN ('running','unknown') OR (operation=? AND status IN ('waiting','completed')))""",
                          (owner, op)).fetchone():
                raise Busy("RECONCILIATION_REQUIRED")
            db.executemany("INSERT OR IGNORE INTO cell_owners(resource,owner) VALUES(?,?)",
                           [(r, owner) for r in resources])
            db.execute("INSERT INTO cell_steps(id,owner,operation,status,session) VALUES(?,?,?,'running',?)",
                       (step_id, owner, op, session))
        if review is not None:
            review.update(status='reserved', replacement_step=step_id)
        return dict(**identity, id=step_id, operation=op, resources=sorted(resources))

    def finish(self, ticket, status, *, session=""):
        if status not in {"completed", "waiting", "unknown", "refused"}:
            raise ValueError("Bad workcell status")
        owner = json.dumps([ticket[k] for k in ("run_id","loop_id","specimen_id")])
        with self.transaction() as db:
            if not db.execute("""UPDATE cell_steps SET status=?, ended=CURRENT_TIMESTAMP,
                              session=CASE WHEN session='' THEN ? ELSE session END
                    WHERE id=? AND owner=? AND operation=? AND status='running'""",
                              (status, session, ticket["id"], owner, ticket["operation"])).rowcount:
                raise Busy("WORKCELL_STEP_MISMATCH")
            if status == "refused" and not db.execute(
                    "SELECT 1 FROM cell_steps WHERE owner=? AND status!='refused'", (owner,)).fetchone():
                db.execute("DELETE FROM cell_owners WHERE owner=?", (owner,))

    def confirm_transfer(self, state):
        """Settle a completed RS job. The queue owns any subsequent pickup handoff."""
        from agents.manipulation.saved_task import placement_context
        from experiments import transfer_mass
        from experiments.resource_claims import action_key
        spec = state.current_experiment_spec
        route = spec.get("fabrication_route") or {}
        packet = state.run_metadata.get("specimen_result") or {}
        assignment = packet.get("device_assignment") or {}
        records = state.run_metadata.get("utm_verifications") or {}
        first = records.get("verification_1") or {}
        proof = first.get("evidence") or {}
        job = transfer_mass.job_id(packet)
        if not (job and matches(state, records) and first.get("confirmed") is True
                and matches(state, proof) and proof.get("detected") is True and proof.get("evidence_path")
                and proof.get("rollout_stopped") is True and not proof.get("virtualized")
                and placement_context(state, proof.get("session_id"))
                and route.get("task") == spec.get("mtc_task")
                and route.get("station") == _pickup(state, _pins(state)[0])
                and route.get("printer") == assignment.get("printer_profile_id")
                and route.get("camera") == assignment.get("camera_key")):
            raise Busy("RS_PLACEMENT_EVIDENCE_REQUIRED")
        try:
            transfer_mass.require(state, self.path.parent)
        except (KeyError, TypeError, ValueError) as exc:
            raise Busy("CAS_MASS_REQUIRED") from exc
        owner, _ = _identity(state)
        action = assignment["action"]
        with self.transaction() as db:
            self._schema(db)
            from experiments.specimen_queue import handed_off
            transferred = handed_off(db, json.dumps([state.run_id, state.experiment_id]), state.loop_count+1, owner)
            if not db.execute("""UPDATE claims SET status='released', updated=CURRENT_TIMESTAMP
                    WHERE action=? AND digest=? AND resource=? AND profile_id=? AND station=?
                    AND revision=? AND task_id=? AND status IN ('terminal','released')
                    AND ((? AND status='released') OR EXISTS(SELECT 1 FROM cell_owners WHERE resource=? AND owner=?))
                    AND EXISTS(SELECT 1 FROM cell_steps WHERE owner=? AND operation='transfer' AND status='completed')""",
                    (action_key(action), action["digest"], assignment["resource"], route["printer"],
                     route["station"], str(assignment["revision"]), job, transferred, "pickup:"+route["station"],
                     owner, owner)).rowcount:
                raise Busy("RS_PRINTER_JOB_MISMATCH")

    def release_verified(self, state):
        execution = current_clear(state)
        records = state.run_metadata.get("utm_verifications", {})
        if (not self.path.exists() or execution.get("success") is not True or execution.get("simulated")
                or not motion_verified(state, execution) or not matches(state, records)
                or records.get("verification_2", {}).get("confirmed") is not True):
            return False
        evidence = records["verification_2"].get("evidence")
        if (not matches(state, evidence) or not execution.get("session_id")
                or evidence.get("session_id") != execution["session_id"]
                or evidence.get("virtualized") or evidence.get("detected") is not False
                or evidence.get("clear_confirmed") is not True):
            return False
        owner, _ = _identity(state)
        with self.transaction() as db:
            self._schema(db)
            last = db.execute("SELECT operation,status,session FROM cell_steps WHERE owner=? ORDER BY rowid DESC LIMIT 1",
                              (owner,)).fetchone()
            if (not last or last["operation"] != "remove" or last["session"] != execution["session_id"]
                    or last["status"] not in ("waiting", "completed") or execution.get("state") != "done"):
                return False
            db.execute("""UPDATE cell_steps SET status='completed', ended=CURRENT_TIMESTAMP
                       WHERE owner=? AND session=? AND operation='remove' AND status='waiting'""",
                       (owner, execution["session_id"]))
            return bool(db.execute("DELETE FROM cell_owners WHERE owner=?", (owner,)).rowcount)


def _manual_session(action, result):
    if action == "rs.recovery.start":
        return json.dumps([result.get("incident_id"), result["attempt_id"]]) if result.get("attempt_id") else ""
    value = result.get("id" if action == "rs.run.start" else "session_id")
    return value if isinstance(value, str) and value.strip() else ""


def _confirmed_manual(result):
    return (result.get("ok", result.get("success")) is True
            and not result.get("failure_code") and not result.get("error")
            and not result.get("safe_stop_recommended") and result.get("outcome") != "unknown"
            and not any(result.get(k) for k in ("busy", "pending", "unknown"))
            and str(result.get("status", "")).lower() in {
                "", "completed", "success", "ok", "executed", "done", "passed", "verified",
                "verified_complete", "data_ready", "exported_on_windows", "succeeded"})


def _terminal_manual(action, result):
    status = str(result.get("status", "")).upper()
    if action == "rs.alignment.start":
        return result.get("busy") is False and status in {"SUCCEEDED", "ERROR"}
    if action == "rs.recovery.start":
        return (result.get("busy") is False and result.get("available") is True
                and not result.get("pending") and not result.get("unknown"))
    if action == "rs.run.start":
        return (result.get("execution_target", "physical") == "physical"
                and status in {"SUCCEEDED", "CANCELED", "CANCELLED"} and not result.get("error"))
    lease = result.get("port_lease")
    return (status in {"STOPPED", "TELEOP_STOPPED", "COMPLETED"} and result.get("ok") is True
            and not result.get("virtual_bridge_simulation") and result.get("mode", "live") == "live"
            and isinstance(lease, dict) and lease.get("current_availability") == "available")
