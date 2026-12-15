"""The agent and the UI share the existing console, session and target boundary."""
import asyncio
import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import task_console
from .console_transport import ConsoleTransport


_startup = ContextVar("reviewed_rs_service", default=None)


@contextmanager
def startup_scope(run_id, service, check):
    """A process-local, one-use grant; not part of tool arguments, logs or replay."""
    token = _startup.set((run_id, service, check))
    try:
        yield
    finally:
        _startup.reset(token)


def prepare_service(provider, payload):
    grant = _startup.get()
    if (not grant or grant[:2] != (payload.get("run_id"), payload.get("service_id"))
            or payload.get("confirm_live_execute") is not True):
        raise PermissionError("RS startup is not bound to this run")
    _startup.set(None)
    grant[2]()  # Recheck after acquiring the robot queue lock.
    cell, entry = task_console._reserve("rs.service.start")
    try:
        grant[2]()  # Revalidate if a different process held SQLite first.
    except Exception:
        cell.record_manual(entry, {"not_dispatched": True})
        raise
    result = provider.prepare_service(grant[1])
    cell.record_manual(entry, result, synchronous=True)
    return result


class Binding(task_console.RunRequest):
    target: Literal["physical", "isaac"]


class Research(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1, str_max_length=160)
    run_id: str
    experiment_id: str
    specimen_id: str
    loop_id: str
    print_job_id: str | None = None


def _finished_placement(run, *, removal=False):
    """Only an executed terminal UTM transfer with release, retreat and home proves task completion."""
    if (run.get("status") != "SUCCEEDED" or run.get("plan_only") is not False
            or not run.get("finished_at")):
        return None
    snapshot = run.get("snapshot") or {}
    states = run.get("node_states") or {}
    if not isinstance(snapshot, dict) or snapshot.get("id") != run.get("task_id") or not isinstance(states, dict):
        return None
    node = _placement_node(snapshot, removal)
    if (not node or states.get(snapshot["root"].get("id")) != "SUCCESS"
            or states.get(node.get("id")) != "SUCCESS"):
        return None
    return {"node_id": node["id"], "source": "mtc_terminal_disposal" if removal else "mtc_terminal_utm_transfer",
            **({"destination":"table"} if removal else {}),
            "robot_run_id": run["id"]}


def _placement_node(snapshot, removal):
    node = snapshot.get("root")
    if removal and snapshot.get("id") != "clear_utm_to_disposal":
        return None
    if not isinstance(node, dict):
        return None
    if node.get("type") == "Sequence":
        children = node.get("children")
        if not isinstance(children, list) or not children or (removal and len(children) != 1):
            return None
        node = children[-1]
    if not isinstance(node, dict) or node.get("type") != "MtcTransfer":
        return None
    params = node.get("params")
    if (not isinstance(params, dict) or params.get("operation") != "run"
            or params.get("destination") != ("table" if removal else "utm_platen")
            or (removal and params.get("source") != "utm_platen") or not isinstance(params.get("mtc"), dict)):
        return None
    branches = params["mtc"].get("branches")
    if not isinstance(branches, list) or not branches:
        return None
    # The console does not identify the winning branch; every alternative must finish clear.
    for branch in branches:
        stages = branch.get("stages") if isinstance(branch, dict) else None
        if not isinstance(stages, list) or any(not isinstance(s, dict) for s in stages[-5:]):
            return None
        if [s.get("target") or s.get("action") for s in stages[-5:]] != ["place", "open", "detach", "retreat", "home"]:
            return None
    return node


def _pickup_node(snapshot):
    """A printer→held→scale→platen sequence, not just a familiar task name."""
    from experiments.workcell import ROUTES
    from .providers.rebot.runtime.console.rebot_tasks.model import MTC_PRINTER_VISION_BACKENDS
    root = snapshot.get("root") or {}
    final = _placement_node(snapshot, removal=False)
    children = root.get("children") or []
    if root.get("type") != "Sequence" or not final or len(children) != 3:
        return None
    view, node, _ = children
    viewing = view.get("params") or {}
    params = node.get("params") or {}
    destination = final["params"]
    station = ROUTES.get(snapshot.get("id"))
    backend = params.get("vision_backend", "graspnet")
    if (node.get("type") == "MtcTransfer" and node.get("id")
            and station in ("printer_left", "printer_right") and params.get("source") == station
            and params.get("operation") == "run" and params.get("destination") == "held_home"
            and (params.get("mtc") or {}).get("grasp_profile") == "held_home"
            and params.get("arm") == destination.get("arm") in ("left", "right")
            and view.get("type") == "MtcTask" and view.get("id") and viewing.get("operation") == "run"
            and (viewing.get("mtc_task") or {}).get("group") == params["arm"] + "_arm"
            and backend in MTC_PRINTER_VISION_BACKENDS
            and destination.get("source") == "held" and destination["mtc"].get("grasp_profile") == "weigh_transfer"):
        return dict(node_id=node["id"], observation_node_id=view["id"], station=station, vision_backend=backend)
    return None


async def _check_pickup_task(binding):
    from .providers.rebot.runtime.console.rebot_tasks.model import to_xml
    doc = await _request("GET", "/tasks/" + binding.task_id, binding.target)
    task = doc["task"]
    if (doc.get("revision") != binding.revision or doc.get("archived_at") or task.get("id") != binding.task_id):
        raise ValueError("Review the current pickup revision")
    to_xml(task, execution_revision=binding.revision, require_mtc_path=True)
    if not _pickup_node(task):
        raise ValueError("Pickup task does not match the reviewed station and transfer")


async def reviewed_removal(revision):
    from .providers.rebot.runtime.console.rebot_tasks.model import to_xml
    try:
        doc = await _request("GET", "/tasks/clear_utm_to_disposal", "physical")
        if doc.get("revision") != revision or doc.get("archived_at"):
            return False
        task = doc["task"]
        to_xml(task, execution_revision=revision, require_mtc_path=True)
        return bool(_placement_node(task, removal=True))
    except (HTTPException, TypeError, KeyError, ValueError, AttributeError):
        return False


def receipt(run):
    """Index both failures and successes without treating task logs as camera demonstrations."""
    keys = ("id", "task_id", "revision", "mode", "execution_target", "status", "started_at",
            "finished_at", "plan_only", "xml_sha256", "research", "node_states", "measurements",
            "measurement_error", "error", "message")
    result = {key: run[key] for key in keys if key in run}
    result["robot_run_id"] = run["id"]
    result["schema"] = "ax4lab.manipulation.receipt.v1"
    if run.get("task_id") == "clear_utm_to_disposal":
        if proof := _finished_placement(run, removal=True):
            result["utm_removal"] = proof
    elif proof := _finished_placement(run):
        result["utm_placement"] = proof
        pickup = _pickup_node(run["snapshot"])
        if pickup and all(run["node_states"].get(pickup[k]) == "SUCCESS" for k in ("node_id", "observation_node_id")):
            # This is an execution receipt, not an image or a physical detection claim.
            result["pickup_execution"] = dict(pickup, robot_run_id=run["id"], source="saved_mtc")
    return result


async def _request(method, path, target, data=None):
    result = await ConsoleTransport(task_console._client).request(method, path, target=target, json_body=data)
    return task_console._response(result.as_httpx(), command=method != "GET")


async def _placement_snapshot(run, binding):
    """Console GET omits the snapshot. Match the actual execution XML, not the task name."""
    from .providers.rebot.runtime.console.rebot_tasks.model import to_xml
    try:
        doc = await _request("GET", "/tasks/" + binding.task_id, binding.target)
        if doc.get("revision") != binding.revision or doc.get("archived_at"):
            return None
        task = doc["task"]
        xml = to_xml(task, execution_revision=binding.revision)
        if hashlib.sha256(xml.encode()).hexdigest() == run["xml_sha256"]:
            return task
    except (HTTPException, TypeError, KeyError, ValueError, AttributeError):
        pass  # Keep the terminal robot receipt for reconciliation; never dispatch again.
    return None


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
        if (binding.task_id == "clear_utm_to_disposal" and target == "physical"
                and binding.mode == "planning" and not await reviewed_removal(binding.revision)):
            raise ValueError("Confirm the saved UTM-to-collection task and revision")
        if target == "physical" and binding.mode == "planning":
            if payload.get("runtime_mode") != "live" or payload.get("confirm_live_execute") is not True:
                raise ValueError("Confirmed live execution required")
            from experiments.transfer_mass import WEIGH
            if binding.task_id in WEIGH:
                if not research.get("print_job_id"):
                    raise ValueError("Printer pickup requires the reviewed print job")
                await _check_pickup_task(binding)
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
    if action != "cancel" and run.get("status") == "SUCCEEDED" and run.get("plan_only") is False:
        run = {**run, "snapshot": await _placement_snapshot(run, binding)}
    return {"ok": True, **receipt(run)}


def call(action, payload):
    try:
        return asyncio.run(_call(action, payload))
    except (HTTPException, KeyError, ValueError, TypeError) as exc:
        return {"ok": False, "status": "UNKNOWN", "failure_code": "MTC_STATUS_REVIEW_REQUIRED",
                "message": str(exc), "robot_run_id": payload.get("robot_run_id")}
