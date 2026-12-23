"""Bind a module gate to its executable graph and scientific inputs."""
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4
import json
from graphs.generated_adapter import GENERATED_MODULE_HANDLER_ID


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def graph_config_digest(graph):
    encoded = json.dumps(graph.model_dump(mode="json"), ensure_ascii=True, sort_keys=True, default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def module_binding(state, stage, graph, graph_digest, modules, owners):
    # Store digests for arbitrary module/specimen configuration; these may contain local details.
    binding = {
        "version": 1, "run_id": state.run_id, "experiment_id": state.experiment_id,
        "session_id": state.active_session_id, "stage": stage.value, "loop": state.loop_count,
        "mode": state.mode.value, "graph_id": graph.id, "graph_version": graph.version,
        "graph_digest": graph_digest, "modules_digest": fingerprint([modules, owners]),
        "goal": state.active_goal, "specimen_digest": fingerprint(state.current_experiment_spec),
        "objective_digest": fingerprint(state.current_experiment_objective),
        "setup_digest": fingerprint(state.run_metadata.get("experimental_setup_snapshot")),
    }
    module = modules.get(stage.value, {})
    if module.get("handler") == GENERATED_MODULE_HANDLER_ID and module.get("safety", {}).get("requires_human_approval"):
        binding["generated_adapter"] = {
            "node_id": graph.node_for_stage(stage.value), "module_id": module["id"],
            "source_sha256": module["metadata"]["generated_adapter_sha256"],
        }
    return binding


def generated_target_matches(gate, binding):
    """Match the displayed review target to the compiled node and source."""
    target = binding["generated_adapter"]
    module_id = target["module_id"]
    return (gate.get("source") == "module_gate" and gate.get("stage") == binding["stage"]
            and gate.get("module_id") == module_id and gate.get("agent") == f"generated:{module_id}"
            and gate.get("gate_key") == f"{binding['stage']}:loop-{binding['loop']}:{module_id}"
            and (gate.get("binding") or {}).get("generated_adapter") == target)


def pending_module_gate(binding, **details):
    return {**details, "binding": binding, "approval_id": f"approval-{uuid4().hex}",
            "source": "module_gate", "status": "pending",
            "requested_at": datetime.now(timezone.utc).isoformat()}


def approval_queue(records):
    items = []
    for record in records.values() if isinstance(records, dict) else ():
        if not isinstance(record, dict) or not record.get("approval_id"):
            continue
        item = {key: record.get(key, "") for key in (
            "approval_id", "title", "reason", "stage", "safety_class", "request_event_id",
            "requested_at", "resolved_event_id", "resolved_at", "decision", "operator")}
        item.update(status="pending" if record.get("status") == "pending" else "resolved", payload=record)
        items.append(item)
    return {"approvals": items, "pending": [i for i in items if i["status"] == "pending"],
            "resolved": [i for i in items if i["status"] == "resolved"]}

def reserve_operator_review(records, limit):
    """Evict the oldest resolved advisory reviews; execution gates keep their own lifecycle."""
    reviews = [key for key, record in records.items()
               if isinstance(record, dict) and record.get("source") == "operator_request"]
    needed = len(reviews) + 1 - max(1, limit)
    if needed <= 0:
        return True
    finished = [key for key in reviews if records[key].get("status") != "pending"]
    if len(finished) < needed:
        return False
    for key in finished[:needed]:
        del records[key]
    return True
