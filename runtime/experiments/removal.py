"""Server-only approval for the independent saved disposal task, never for a transfer."""
import hmac
import json
import re
import secrets

from experiments.device_selection import RS

_KEY = secrets.token_bytes(32)
AUTO_TASK = "utm-pick-auto"
DISPOSAL_POSES = (("left", "TR"), ("right", "TR_R"))
LEGACY_TASK = "clear_utm_to_disposal"
REMOVAL_TASKS = (AUTO_TASK, LEGACY_TASK)


def matches_identity(task, identity):
    """Read-only linkage between a reviewed saved task and its executable content."""
    return bool(
        isinstance(task, dict) and isinstance(identity, dict)
        and identity.get("task_id") == task.get("task_id") in REMOVAL_TASKS
        and type(identity.get("revision")) is int and type(task.get("revision")) is int
        and identity["revision"] == task["revision"] > 0
        and task.get("target") == "physical" and task.get("mode") == "planning"
        and all(isinstance(identity.get(k), str) and re.fullmatch("[a-f0-9]{64}", identity[k])
                for k in ("task_sha256", "xml_sha256"))
    )


def _seal(state, task):
    spec = state.current_experiment_spec
    data = [state.run_id, state.experiment_id, state.loop_count, spec["specimen_id"],
            spec["specimen_size_mm"], spec["experiment_devices"], task]
    return hmac.digest(_KEY, json.dumps(data, sort_keys=True).encode(), "sha256").hex()


def issue(state, task):
    if (state.mode.value != "live" or state.current_experiment_spec["experiment_devices"]["robot"] != RS
            or task.get("task_id") not in REMOVAL_TASKS or task.get("mode") != "planning"
            or task.get("target") != "physical" or type(task.get("revision")) != int or task["revision"] < 1):
        raise ValueError("Review the RS removal task")
    state.current_experiment_spec.update(removal=dict(task), removal_review=_seal(state, task))


def authorized(state):
    spec = state.current_experiment_spec
    try:
        return (state.mode.value == "live" and bool(spec.get("removal_review"))
                and hmac.compare_digest(spec["removal_review"], _seal(state, spec["removal"])))
    except (KeyError, TypeError):
        return False


def verified(state, execution):
    record = state.run_metadata.get("mtc_clear_execution") or {}
    receipt = record.get("receipt") or {}
    proof = receipt.get("utm_removal")
    task = state.current_experiment_spec.get("removal") or {}
    research = record.get("research") or {}
    return bool(authorized(state) and isinstance(proof, dict) and execution.get("removal_evidence") == proof
                and record.get("robot_run_id") and record.get("confirm_live_execute") is True
                and receipt.get("research") == {**research, "target": "physical"}
                and research.get("run_id") == state.run_id and research.get("experiment_id") == state.experiment_id
                and research.get("specimen_id") == state.current_experiment_spec.get("specimen_id")
                and research.get("loop_id") == f"loop-{state.loop_count}"
                and all(receipt.get(key) == task.get(key) for key in ("task_id", "mode", "revision"))
                and receipt.get("status") == "SUCCEEDED" and receipt.get("plan_only") is False
                and record.get("mtc_task") == state.current_experiment_spec["removal"]
                and receipt.get("robot_run_id") == proof.get("robot_run_id") == record.get("robot_run_id"))
