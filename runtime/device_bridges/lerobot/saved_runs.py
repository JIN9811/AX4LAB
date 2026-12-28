"""The agent and the UI share the existing console, session and target boundary."""
import asyncio
import hashlib
import json
import re
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from . import task_console
from .console_transport import ConsoleTransport
from experiments.removal import AUTO_TASK, LEGACY_TASK, REMOVAL_TASKS
from .platen_removal import motion_evidence, removal_paths, task_model


_OBSERVATION = "observation_return_proof"
_OWNER_UNAVAILABLE = "Planning owner unavailable: output disabled, held, faulted, or owner feedback stale"
_scene = ContextVar("reviewed_scene_retry", default=None)


@contextmanager
def scene_scope(review, request):
    # Available to this registered start only. Never reconstructed from transport arguments.
    grant = {k:review[k] for k in ('source','approval','operator_confirmed')}
    for key in ('empty_return_review','platen_return_review',_OBSERVATION):
        if key in review:
            grant[key] = review[key]
    token = _scene.set(dict(grant=grant, request=deepcopy(request),
                            history=deepcopy(review.get("observation_history", []))))
    try:
        yield
    finally:
        _scene.reset(token)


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
    if removal and run["task_id"] == AUTO_TASK:
        return motion_evidence(run)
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
            and backend in task_model().MTC_PRINTER_VISION_BACKENDS
            and destination.get("source") == "held" and destination["mtc"].get("grasp_profile") == "weigh_transfer"):
        return dict(node_id=node["id"], observation_node_id=view["id"], station=station, vision_backend=backend)
    return None


def _pickup_key(binding, doc):
    # The compiler preserves parameter order in XML attributes. A sorted
    # document digest could match a different byte representation.
    packet = [binding.model_dump(), doc["revision"], doc.get("archived_at"), doc["task"]]
    return hashlib.sha256(json.dumps(packet, allow_nan=False).encode()).hexdigest()


def _pickup_xml(binding, doc):
    """Compile the reviewed behavior tree without contacting a planning service."""
    task = doc["task"]
    if (doc.get("revision") != binding.revision or doc.get("archived_at") or task.get("id") != binding.task_id):
        raise ValueError("Review the current pickup revision")
    xml = task_model().to_xml(task, execution_revision=binding.revision, require_mtc_path=True)
    if not _pickup_node(task):
        raise ValueError("Pickup task does not match the reviewed station and transfer")
    return hashlib.sha256(xml.encode()).hexdigest()


async def _check_pickup_task(binding):
    from utils.workcell_prediction import current
    doc = await _request("GET", "/tasks/" + binding.task_id, binding.target)
    prediction = current()
    pickup = prediction.get("pickup")
    if pickup and pickup[0] == _pickup_key(binding, doc):
        prediction["report"]["motion_reused"] = True
        return pickup[1]
    return _pickup_xml(binding, doc)


async def removal_identity(revision, task_id=LEGACY_TASK):
    """Validate and fingerprint the same task document. No extra request or dispatch."""
    if task_id not in REMOVAL_TASKS or type(revision) is not int or revision < 1:
        return None
    try:
        to_xml = task_model().to_xml
        doc = await _request("GET", "/tasks/" + task_id, "physical")
        if (type(doc.get("revision")) is not int or doc["revision"] != revision
                or doc.get("archived_at") or doc.get("archived") or doc["task"]["id"] != task_id):
            return None
        task = doc["task"]
        xml = to_xml(task, execution_revision=revision, require_mtc_path=True)
        paths = removal_paths(task) if task_id == AUTO_TASK else _placement_node(task, removal=True)
        if not paths:
            return None
        return dict(task_id=task_id, revision=revision,
                    task_sha256=hashlib.sha256(json.dumps(task, sort_keys=True, allow_nan=False).encode()).hexdigest(),
                    xml_sha256=hashlib.sha256(xml.encode()).hexdigest())
    except (HTTPException, TypeError, KeyError, ValueError, AttributeError):
        return None


async def reviewed_removal(revision, task_id=LEGACY_TASK):
    return bool(await removal_identity(revision, task_id))


def receipt(run, *, diagnostics=False):
    """Index both failures and successes without treating task logs as camera demonstrations."""
    keys = ("id", "task_id", "revision", "mode", "execution_target", "status", "started_at",
            "finished_at", "plan_only", "xml_sha256", "research", "node_states", "measurements",
            "measurement_error", "error", "message", "retry_of", "retry_approval", _OBSERVATION)
    result = {key: run[key] for key in keys if key in run}
    result["robot_run_id"] = run["id"]
    if diagnostics and (failure := first_failure(run)):
        result["first_failure"] = failure
    result["schema"] = "ax4lab.manipulation.receipt.v1"
    if run.get("task_id") in REMOVAL_TASKS:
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
    try:
        to_xml = task_model().to_xml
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


def _observation_history(history, before, prior, grant, xml_sha256):
    """Every earlier entry must be the consecutive parent of a verified observation."""
    if not history:
        return
    serial = prior[::-1]
    if (grant.get(_OBSERVATION) is None or len(serial) != len(history)+1
            or before[:len(prior)] != prior or "retry_of" in serial[0] or "retry_approval" in serial[0]
            or len({r["id"] for r in prior}) != len(prior)
            or any(len({r[key] for r in [*history, grant]}) != len(prior)
                   for key in ("source","approval",_OBSERVATION))):
        raise ValueError("Observation history does not match this request")
    for row, parent, child in zip(history, serial[:-1], serial[1:], strict=True):
        if (parent.get("status") != "FAILED" or parent.get("mode") != "planning"
                or parent.get("revision") != child.get("revision") or parent.get("plan_only") is not False
                or parent.get("execution_target") != "physical" or parent.get("xml_sha256") != xml_sha256
                or not parent.get("finished_at") or parent["id"] != row["source"]
                or child.get("retry_of") != row["source"] or child.get("retry_approval") != row["approval"]
                or child.get(_OBSERVATION) != row[_OBSERVATION]
                or any(k in parent for k in ("measurements","measurement_error","pickup_execution","utm_placement",
                                             "attachment","empty_return_review","platen_return_review","scene_retry_eligible"))):
            raise ValueError("Observation parent or approval changed")


def _review_observation(grant, status, prior, failed, xml_sha256, *, repeated=False):
    """The console verifies the worker trace. Bind it to this request and the checked task."""
    backend = status["backend"]
    recovery = backend.get("execution_recovery") or {}
    if (set(grant) != {"source", "approval", "operator_confirmed", _OBSERVATION}
            or grant["operator_confirmed"] is not True or grant["source"] == grant["approval"]
            or not all(isinstance(grant[k], str) and re.fullmatch("[0-9a-f]{"+str(n)+"}", grant[k])
                       for k,n in (("source",32),("approval",32),(_OBSERVATION,64)))
            or status.get("active_run") or backend.get("connected") is not True
            or backend.get("ready") is not True or backend.get("busy") is not False
            or backend.get("unresolved") is not False or backend.get("recovery_required") is not False
            or backend.get("attachment") or recovery.get("state") != "ready"
            or recovery.get("home_hold") is not True):
        raise ValueError("Observation retry requires a fresh supported home and its bound grant")
    if (not xml_sha256 or failed.get("xml_sha256") != xml_sha256 or failed.get("plan_only") is not False
            or failed.get("mode") != "planning" or failed.get("execution_target") != "physical"
            or not failed.get("finished_at")
            or failed.get("observation_retry_proof" if repeated else _OBSERVATION) != grant[_OBSERVATION]
            or (not repeated and any(k in failed for k in ("retry_of","retry_approval","observation_retry_proof")))
            or any(failed.get(k) != v for k,v in prior.items())
            or any(k in failed for k in ("measurements", "measurement_error", "pickup_execution",
                                         "utm_placement", "attachment",
                                         "empty_return_review", "platen_return_review", "scene_retry_eligible"))):
        raise ValueError("Observation receipt does not match the current console history")


def observation_retry_matches(run, grant, xml_sha256):
    """Check both a POST receipt and a recovered acknowledgement by the same rule."""
    ident = run.get("id")
    return bool(isinstance(ident, str) and re.fullmatch("[0-9a-f]{32}", ident)
                and ident != grant["source"] and run.get("plan_only") is False
                and xml_sha256 and run.get("xml_sha256") == xml_sha256
                and run.get("retry_of") == grant["source"] and run.get("retry_approval") == grant["approval"]
                and grant.get(_OBSERVATION) and run.get(_OBSERVATION) == grant[_OBSERVATION])


def first_failure(run):
    """Keep the earliest failed action, even if a subsequent fallback overwrote the summary."""
    if run.get("status") not in ("FAILED", "UNKNOWN", "CANCELED"):
        return None
    events = run.get("events")
    if not isinstance(events, (list, tuple)):
        return None
    for event in events:
        if (isinstance(event, dict) and event.get("node_id") and event.get("status") == "FAILURE"
                and isinstance(event.get("message"), str) and event["message"].strip()):
            result = dict(node=str(event["node_id"])[:128], detail=event["message"][:320])
            outcome = event.get("motion_outcome")
            if isinstance(outcome, dict) and isinstance(outcome.get("phase"), str):
                result["phase"] = outcome["phase"][:64]
            return result
    return None


def _planning_refusal(message, admission, *, owner_state=None):
    code = "RS_PLANNING_OWNER_UNAVAILABLE" if message == _OWNER_UNAVAILABLE else "RS_PLANNING_NOT_READY"
    return dict(ok=False, status="REFUSED", not_dispatched=True, failure_code=code, admission=admission,
                message=message or "Planning runtime is not ready.",
                **({"owner_state": owner_state} if isinstance(owner_state, str) else {}))


async def _call(action, payload, *, provider=None):
    if action not in ("start", "status", "cancel"):
        raise ValueError("Unknown task command")
    binding = Binding.model_validate(payload["mtc_task"])
    target = binding.target
    research = Research.model_validate(payload["research"]).model_dump(exclude_none=True)
    research["target"] = target
    request = binding.model_dump(exclude={"target"})
    if action == "start":
        from experiments.transfer_mass import WEIGH
        pickup_xml = None
        if payload.get("dry_run") is not False:
            raise ValueError("Only an explicit execution may start a saved task")
        if (binding.task_id in REMOVAL_TASKS and target == "physical"
                and binding.mode == "planning" and not await reviewed_removal(binding.revision, binding.task_id)):
            raise ValueError("Confirm the saved UTM-to-collection task and revision")
        if target == "physical" and binding.mode == "planning":
            if payload.get("runtime_mode") != "live" or payload.get("confirm_live_execute") is not True:
                raise ValueError("Confirmed live execution required")
            if binding.task_id in WEIGH:
                if not research.get("print_job_id"):
                    raise ValueError("Printer pickup requires the reviewed print job")
                pickup_xml = await _check_pickup_task(binding)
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
        if not isinstance(before, list) or not all(isinstance(row, dict) and row.get("id") for row in before):
            raise ValueError("Task console history unavailable")
        prior = [r for r in before if r.get('research') == research and r.get('task_id') == binding.task_id]
        scope = _scene.get()
        extra = {}
        if scope is not None:
            grant = scope.pop('grant', None)
            history = scope.get('history', [])
            proof = (grant or {}).get('empty_return_review')
            returned = (grant or {}).get('platen_return_review')
            task_ok = binding.task_id == AUTO_TASK if returned else binding.task_id in WEIGH
            if (not grant or target != 'physical' or binding.mode != 'planning' or not task_ok
                    or (returned and (proof or backend.get('execution_recovery',{}).get('home_hold') is not True))
                    or (history and _OBSERVATION not in grant)
                    or len(prior) != (2 if proof else 1+len(history))
                    or (proof and (prior[0].get('retry_of')!=prior[1]['id'] or prior[1]['status']!='FAILED'))
                    or before[0]['id'] != prior[0]['id'] or prior[0]['id'] != grant['source']
                    or prior[0]['status'] != 'FAILED' or prior[0]['revision'] != binding.revision
                    or any(payload.get(k) != v for k,v in scope['request'].items())):
                raise ValueError('No matching reviewed observation failure')
            failed = await _request('GET','/runs/'+grant['source'],target)
            if _OBSERVATION in grant:
                _observation_history(history, before, prior, grant, pickup_xml)
                _review_observation(grant, status, prior[0], failed, pickup_xml, repeated=bool(history))
            elif not (failed.get('platen_return_review') == returned if returned else
                      failed.get('empty_return_review') == proof if proof else failed.get('scene_retry_eligible') is True):
                raise ValueError('No matching reviewed observation failure')
            extra = {'scene_retry':grant}
        elif prior:
            raise ValueError("Existing research execution requires reconciliation by robot run ID")
        physical = target == "physical" and binding.mode == "planning"
        unbound = not (status.get("active_run") or backend.get("busy") or backend.get("unresolved")
                       or payload.get("robot_run_id"))
        if physical and backend.get("ready") is False:
            if not unbound:
                raise ValueError("Reconcile the existing robot execution before starting another task")
            recovery = backend.get("execution_recovery") or {}
            return _planning_refusal(backend.get("message"), "preflight", owner_state=recovery.get("state"))
        # Only this point can submit a new task. Status and cancellation remain available.
        from . import live_platen
        if live_platen.uses_platen(binding.model_dump()):
            surface = live_platen.observe(provider)
            if not surface["ready"]:
                return dict(ok=False, status="REFUSED", not_dispatched=True,
                            failure_code=surface["failure_code"], message=surface["note"])
        previous_ids = {row["id"] for row in before}
        try:
            run = await _request("POST", "/runs", target, {**request, "research": research, **extra})
        except HTTPException as exc:
            # Rebot rejects this exact conflict under Runs.start's lock, before
            # allocating a run ID. Never infer non-dispatch from a timeout.
            if physical and unbound and exc.status_code == 409 and exc.detail == _OWNER_UNAVAILABLE:
                after = (await _request("GET", "/runs", target))["runs"]
                if after == before and {row["id"] for row in after} == previous_ids:
                    return _planning_refusal(exc.detail, "console_rejected")
                raise
            # A timed-out acknowledgement can follow a successful dispatch. Read once, never re-post.
            if exc.status_code not in (502, 504):
                raise
            history = await _request("GET", "/runs", target)
            matches = [r for r in history["runs"] if r.get("research") == research
                       and r.get("task_id") == binding.task_id and r.get('id') not in previous_ids]
            if len(matches) != 1:
                raise
            run = matches[0]
        if extra and (run.get('retry_of') != grant['source'] or run.get('retry_approval') != grant['approval']
                      or (returned and run.get('platen_return_review') != returned)
                      or (_OBSERVATION in grant and not observation_retry_matches(run, grant, pickup_xml))):
            raise ValueError('Recovery receipt mismatch')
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
    return {"ok": True, **receipt(run, diagnostics=True)}


def call(action, payload, *, provider=None):
    try:
        return asyncio.run(_call(action, payload, provider=provider))
    except (HTTPException, KeyError, ValueError, TypeError) as exc:
        return {"ok": False, "status": "UNKNOWN", "failure_code": "MTC_STATUS_REVIEW_REQUIRED",
                "message": str(exc), "robot_run_id": payload.get("robot_run_id"),
                **({"retryable_status": True} if action == "status" and isinstance(exc, HTTPException)
                   and exc.status_code in (502, 503, 504) else {})}
