"""The agent and the UI share the existing console, session and target boundary."""
import asyncio
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import task_console
from .console_transport import ConsoleTransport


class Binding(task_console.RunRequest):
    target: Literal["physical", "isaac"]


class Research(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1, str_max_length=160)
    run_id: str
    experiment_id: str
    specimen_id: str
    loop_id: str
    print_job_id: str | None = None


def receipt(run):
    """Index both failures and successes without treating task logs as camera demonstrations."""
    keys = ("id", "task_id", "revision", "mode", "execution_target", "status", "started_at",
            "finished_at", "plan_only", "xml_sha256", "research", "node_states", "measurements",
            "measurement_error", "error", "message")
    result = {key: run[key] for key in keys if key in run}
    result["robot_run_id"] = run["id"]
    result["schema"] = "ax4lab.manipulation.receipt.v1"
    return result


async def _request(method, path, target, data=None):
    result = await ConsoleTransport(task_console._client).request(method, path, target=target, json_body=data)
    return task_console._response(result.as_httpx(), command=method != "GET")


async def _call(action, payload):
    if action not in ("start", "status", "cancel"):
        raise ValueError("Unknown task command")
    binding = Binding.model_validate(payload["mtc_task"])
    target = binding.target
    research = Research.model_validate(payload["research"]).model_dump(exclude_none=True)
    research["target"] = target
    request = binding.model_dump(exclude={"target"})
    if action == "start":
        if payload.get("dry_run") is not False:
            raise ValueError("Only an explicit execution may start a saved task")
        if target == "physical" and binding.mode == "planning":
            if payload.get("runtime_mode") != "live" or payload.get("confirm_live_execute") is not True:
                raise ValueError("Confirmed live execution required")
        elif payload.get("runtime_mode") != "test" or (target == "isaac" and binding.mode != "planning"):
            raise ValueError("Test mode and a matching simulation target required")
        status = await _request("GET", "/status", target)
        backend = status["backend"]
        if (backend.get("research_binding") != 1 or backend.get("mode") != binding.mode or
                (binding.mode == "planning" and backend.get("environment") !=
                 ("isaac_sim" if target == "isaac" else "physical")) or
                (binding.mode == "simulation" and target != "physical")):
            raise ValueError("Task console version, mode or target does not match")
        # Console v1 deduplicates by research + task. An old receipt can
        # otherwise masquerade as a new dispatch even on a successful POST.
        before = (await _request("GET", "/runs", target))["runs"]
        if any(r.get("research") == research and r.get("task_id") == binding.task_id for r in before):
            raise ValueError("Existing research execution requires reconciliation by robot run ID")
        previous_ids = {row["id"] for row in before}
        try:
            run = await _request("POST", "/runs", target, {**request, "research": research})
        except HTTPException as exc:
            # A timed-out acknowledgement can follow a successful dispatch. Read once, never re-post.
            if exc.status_code not in (502, 504):
                raise
            history = await _request("GET", "/runs", target)
            matches = [r for r in history["runs"] if r.get("research") == research
                       and r.get("task_id") == binding.task_id]
            if len(matches) != 1:
                raise
            run = matches[0]
        if run["id"] in previous_ids:
            raise ValueError("Task acknowledgement predates this dispatch")
    else:
        ident = payload["robot_run_id"]
        if not isinstance(ident, str) or len(ident) != 32 or any(c not in '0123456789abcdef' for c in ident):
            raise ValueError("Invalid robot run ID")
        try:
            run = await _request("GET", "/runs/" + ident, target)
        except HTTPException as exc:
            if action != "status" or exc.status_code not in (502, 503, 504):
                raise
            run = await _request("GET", "/runs/" + ident, target)
        if run["id"] != ident:
            raise ValueError("Robot run ID mismatch")
    if (run.get("research") != research or run.get("execution_target", "physical") != target or
            any(run.get(k) != v for k, v in request.items())):
        raise ValueError("Unexpected task identity. Review the execution before continuing.")
    if action == "cancel":
        run = await _request("POST", "/runs/" + ident + "/cancel", target, {})
        if run.get("id") != ident or run.get("research") != research:
            raise ValueError("Cancellation receipt does not match the requested execution")
    return {"ok": True, **receipt(run)}


def call(action, payload):
    try:
        return asyncio.run(_call(action, payload))
    except (HTTPException, KeyError, ValueError, TypeError) as exc:
        return {"ok": False, "status": "UNKNOWN", "failure_code": "MTC_STATUS_REVIEW_REQUIRED",
                "message": str(exc), "robot_run_id": payload.get("robot_run_id")}
