"""Read a disconnected run's committed evidence without dispatching or acquiring claims."""
from collections import deque
from graphlib import TopologicalSorter
import json
import math

from experiments.disconnected_lab import cycle
from experiments.disconnected_lab.contracts import FEMResultRoute, Route, is_fem_result_route
from experiments.disconnected_lab.provenance import fem_evidence

LOG_TAIL_BYTES = 128 * 1024
RECENT_EVENTS = 24


def recent_history(path, root, plan, route_digest, nodes):
    # The structured log is shared by agents. A missing or truncated tail cannot establish stage completion.
    if not path.is_file() or path.is_symlink() or path.resolve().parent != root.parent:
        return [], "Run log unavailable"
    with path.open("rb") as log:
        start = max(0, log.seek(0, 2) - LOG_TAIL_BYTES)
        log.seek(start)
        tail = log.read(LOG_TAIL_BYTES)
    lines = tail.splitlines()[1 if start else 0:]
    events = deque(maxlen=RECENT_EVENTS)
    limited = bool(start)
    for line in lines:
        try:
            event = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if not isinstance(event, dict) or event.get("run_id") != plan["run_id"]:
            continue
        payload = event.get("payload")
        if (not isinstance(payload, dict) or payload.get("route_digest") != route_digest
                or payload.get("loop_index") != plan["cycle"]):
            continue
        node = nodes.get(payload.get("node_id"))
        if not node or payload.get("module_id") != node.action or payload.get("specimen_id") != plan["specimen_id"]:
            continue
        if event.get("event_type") not in {"lab.stage.claimed", "lab.stage.waiting", "lab.stage.completed"}:
            continue
        limited |= len(events) == RECENT_EVENTS
        item = {"timestamp": event.get("timestamp"), "node": node.id, "attempt": payload.get("attempt_index"),
                "message": event.get("message"), "event": event["event_type"]}
        if "job_ids" in payload:
            item.update(job_ids=payload["job_ids"], receipt=payload.get("artifact_id"))
        events.append(item)
    return list(events), "Showing recent entries only" if limited else ""


def checkpoint_progress(root, run_id, state):
    plan = state["plan"]
    if (plan["run_id"] != run_id or plan["transport"] != "recording_only" or plan["evidence"] != "synthetic"
            or plan["schema"] != "ax4lab.disconnected_lab.v1"):
        raise ValueError("Unexpected rehearsal identity")
    kind = FEMResultRoute if is_fem_result_route(plan["route"]) else Route
    nodes = {node.id: node for node in kind.model_validate(plan["route"]).steps}
    order = list(TopologicalSorter({node.id: node.after for node in nodes.values()}).static_order())
    done = state["order"]
    if done != order[:len(done)] or set(state["completed"]) != set(done):
        raise ValueError("Receipt order does not match the reviewed dependencies")
    if any((root / name).is_symlink() for name in ["compression.csv", *(node + ".json" for node in done)]):
        raise ValueError("Unexpected receipt location")

    status = state["status"]
    approved = state["approved"] == state["digest"]
    next_node = order[len(done)] if len(done) < len(order) else None
    inflight = state["inflight"]
    if (status not in {"awaiting_approval", "ready", "running", "waiting_mass", "complete"}
            or (status == "awaiting_approval" and (state["approved"] is not None or done))
            or (status in {"awaiting_approval", "ready"} and state.get("attempts"))
            or (status != "awaiting_approval" and not approved)
            or (status == "ready" and done)
            or (status == "complete" and next_node is not None)
            or (inflight is not None and (status != "running" or inflight != next_node))
            or (status == "waiting_mass" and (not next_node or nodes[next_node].action != "cas.mass"))):
        raise ValueError("Checkpoint and recorded effects disagree")
    return nodes, order, next_node


def read_trace(root, run_id, log_path, *, on_receipt=None):
    checkpoint = root / "checkpoint.json"
    if root.is_symlink() or checkpoint.is_symlink():
        raise ValueError("Unexpected evidence location")
    if not checkpoint.exists():
        return None
    state = cycle.read(checkpoint)
    nodes, order, next_node = checkpoint_progress(root, run_id, state)
    plan, done = state["plan"], state["order"]
    status, inflight = state["status"], state["inflight"]
    approved = state["approved"] == state["digest"]
    summaries = {}

    def summarize(row):
        node = nodes[row["stage"]]
        if (row["stage"] != done[len(summaries)] or row["action"] != node.action or row["run_id"] != run_id
                or row["cycle"] != plan["cycle"] or row["specimen_id"] != plan["specimen_id"]
                or row["approved_digest"] != state["digest"] or row["source"] != "synthetic_rehearsal"):
            raise ValueError("Receipt belongs to another stage or route")
        data = row["data"]
        if node.action == "x2d.prepare":
            result = data["stage_receipt"]
        elif node.action == "b601.transfer":
            result = f'{len(data["recorded_goals"])} recorded arm goals'
        elif node.action == "cas.mass":
            result = f'Net mass {data["net_kg"]:.6g} kg'
        else:
            result = f'{len(data["utm"]["force_n"])} force/displacement samples'
        summaries[node.id] = result
        if on_receipt is not None:
            on_receipt(row, state["completed"][node.id])

    fem = cycle.verify(root, state, read_receipt=summarize)
    stages = []
    for name in order:
        node = nodes[name]
        stage_status = "Completed" if name in summaries else "Pending"
        if name == next_node:
            stage_status = {"awaiting_approval": "Awaiting approval", "ready": "Ready", "running": "Next",
                            "waiting_mass": "Waiting for mass"}[status]
            if name == inflight:
                stage_status = "Outcome unconfirmed"
        stages.append({"id": name, "action": node.action, "after": node.after, "status": stage_status,
                       "attempt": state.get("attempts", {}).get(name), "summary": summaries.get(name),
                       "receipt": state["completed"].get(name)})
    mass_attempt = state.get("attempts", {}).get(next_node) if status == "waiting_mass" else None
    events, history_note = recent_history(log_path, root, plan, state["digest"], nodes)
    return {"design": plan.get("design"), "fem": fem, "goal": plan["goal"], "specimen": plan["specimen_id"], "cycle": plan["cycle"],
            "status": status, "approved": approved, "digest": state["digest"], "inflight": inflight,
            "mass_attempt": mass_attempt, "reason": state.get("reason"), "stages": stages, "events": events, "history_note": history_note}


def specimen_evidence(root, run_id, log_path, fem_result=None):
    stages = []
    mass = utm = None

    def collect(row, receipt):
        nonlocal mass, utm
        stage, data = row["stage"], row["data"]
        path = f"disconnected_lab/{stage}.json"
        stages.append({"stage": stage, "action": row["action"], "receipt": receipt, "path": path,
                       "attempt": row.get("attempt"), "commands": row.get("commands")})
        if row.get("commands") is not None and row["action"] == "b601.transfer":
            goals = data["recorded_goals"]
            jobs = {entry["job_id"]: entry for entry in row["commands"]}
            if (len(jobs) != 2 or len(row["commands"]) != 2 or set(goals) != {"left", "right"} or
                    {goal["job_id"] for goal in goals.values()} != jobs.keys()):
                raise ValueError("Missing or ambiguous recorded arm command")
            for side, goal in goals.items():
                owner = json.loads(goal["serialized_owner_json"])
                job = jobs[goal["job_id"]]
                if owner["id"] != job["command_id"] or owner["side"] != side or job["evidence"] != "recorded_command":
                    raise ValueError("Arm job differs from the recorded owner command")
        if row["action"] == "cas.mass":
            if (data["source"] != "synthetic_cas" or data["unit"] != "kg" or
                    not math.isfinite(data["net_kg"]) or data["net_kg"] <= 0 or
                    data["input"]["specimen_id"] != row["specimen_id"] or data["input"]["run_id"] != run_id or
                    data["input"]["cycle"] != row["cycle"]):
                raise ValueError("Unbound CAS mass")
            mass = {"kg": data["net_kg"], "source": data["source"], "receipt": receipt, "raw_file": None}
        if row["action"] == "qm100te.compression":
            record = data["utm"]
            prov = record["provenance"]
            if (not mass or row["parent_sha256"] != mass["receipt"] or record["specimen_id"] != row["specimen_id"] or
                    prov["specimen_mass_kg"] != mass["kg"] or prov["source"] != "synthetic_qmesys_csv" or
                    prov["run_id"] != run_id or data["raw_file"] != "compression.csv"):
                raise ValueError("UTM record does not match CAS or the original CSV")
            utm = {"test_id": record["test_id"], "source": prov["source"], "fidelity": "utm",
                   "mass_receipt": mass["receipt"], "receipt": receipt,
                   "raw_file": "disconnected_lab/compression.csv", "raw_sha256": data["raw_sha256"]}

            if "sea_context_sha256" in prov:
                utm["sea_context_sha256"] = prov["sea_context_sha256"]

    trace = read_trace(root, run_id, log_path, on_receipt=collect)
    if trace is None:
        raise ValueError("No reviewed run")
    fem = trace["fem"]
    if fem_result is not None:
        if not trace["approved"] or not utm or (fem and fem_result != fem["record"]):
            raise ValueError("FEA comparison requires the completed approved route and its bound record")
        if not fem:
            fem = fem_evidence(root.parent, fem_result, trace["specimen"], trace["design"])
    completed = {row["stage"]: row for row in stages}
    events = []
    history_note = trace["history_note"]
    for event in trace["events"]:
        if event["event"] == "lab.stage.completed" and "job_ids" in event:
            row = completed.get(event["node"])
            if (not row or row["commands"] is None or event["receipt"] != row["receipt"] or
                    event["attempt"] != row["attempt"] or event["job_ids"] != [j["job_id"] for j in row["commands"]]):
                history_note = "Unmatched command event excluded. " + trace["history_note"]
                continue
        events.append(event)
    return {"run_id": run_id, "specimen_id": trace["specimen"], "cycle": trace["cycle"],
            "route_digest": trace["digest"], "design": trace["design"], "stages": stages, "mass": mass,
            "utm": utm, "fem": fem, "events": events, "history_note": history_note.strip()}
