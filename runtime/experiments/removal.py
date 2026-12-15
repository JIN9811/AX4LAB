"""Server-only approval for the independent saved disposal task, never for a transfer."""
import hmac
import json
import secrets

from experiments.device_selection import RS

_KEY = secrets.token_bytes(32)


def _seal(state, task):
    spec = state.current_experiment_spec
    data = [state.run_id, state.experiment_id, state.loop_count, spec["specimen_id"],
            spec["specimen_size_mm"], spec["experiment_devices"], task]
    return hmac.digest(_KEY, json.dumps(data, sort_keys=True).encode(), "sha256").hex()


def issue(state, task):
    if (state.mode.value != "live" or state.current_experiment_spec["experiment_devices"]["robot"] != RS
            or task.get("task_id") != "clear_utm_to_disposal" or task.get("mode") != "planning"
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
    return bool(authorized(state) and proof and execution.get("removal_evidence") == proof
                and receipt.get("status") == "SUCCEEDED" and receipt.get("plan_only") is False
                and record.get("mtc_task") == state.current_experiment_spec["removal"]
                and receipt.get("robot_run_id") == proof.get("robot_run_id") == record.get("robot_run_id"))
