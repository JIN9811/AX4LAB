"""AX4LAB adapter for the local B601 Tasks catalog and run lifecycle."""
from ipaddress import ip_address
import re
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field

from .workcell_alignment import router as alignment_router
from .console_transport import ConsoleTransport

CONSOLE_URL = "http://127.0.0.1:8787"
API_PREFIX = "/api/lerobot/b601"
router = APIRouter(prefix=API_PREFIX)
_Identifier = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    revision: int = Field(ge=1)
    mode: Literal["planning", "simulation"]


def _local_operator(request: Request) -> None:
    """Preserve the local console's effect boundary through this relay."""
    try:
        local_peer = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        local_peer = False
    origin = request.headers.get("origin")
    if (
        not local_peer
        or request.url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or (origin is not None and origin != str(request.base_url).rstrip("/"))
        or request.headers.get("sec-fetch-site") not in {None, "none", "same-origin"}
    ):
        raise HTTPException(403, "B601 commands require a local same-origin caller")


router.include_router(alignment_router, dependencies=[Depends(_local_operator)])


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=CONSOLE_URL, timeout=httpx.Timeout(10.0, connect=2.0),
                             trust_env=False, follow_redirects=False)


def _response(response: httpx.Response, *, command: bool = False) -> dict:
    try:
        value = response.json()
    except ValueError as exc:
        if command:
            raise HTTPException(502, "B601 command acknowledgement invalid. Check run status before retrying.") from exc
        raise HTTPException(502, "Invalid B601 task console response") from exc
    if not isinstance(value, dict):
        raise HTTPException(502, "Invalid B601 task console response")
    if response.is_success:
        return value
    if response.status_code in {400, 403, 404, 409, 422}:
        reason = value.get("error")
        raise HTTPException(response.status_code, reason if isinstance(reason, str) else "B601 task request rejected")
    if command:
        raise HTTPException(502, "B601 command acknowledgement unavailable. Check run status before retrying.")
    raise HTTPException(503, "B601 task console unavailable")


def _workcell():
    from app.main import RUNTIME_PATHS
    from experiments.workcell import Workcell
    return Workcell(RUNTIME_PATHS.memory_root)


def _reserve(action):
    from experiments.workcell import Busy
    cell = _workcell()
    try:
        return cell, cell.begin_manual(action)
    except Busy as exc:
        raise HTTPException(409, str(exc)) from exc


async def _settle_finished(transport, cell, run=None):
    session = cell.pending_mtc_run()
    if not session or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", session):
        return False
    try:
        if run is None:
            result = await transport.request("GET", "/runs/" + session, target="physical")
            run = _response(result.as_httpx())
        if run.get("id") != session or run.get("execution_target") != "physical":
            return False
        if run.get("status") != "FAILED":
            return cell.observe_manual("rs.run.status", run)
        status = await transport.request("GET", "/status", target="physical")
        return cell.settle_idle_mtc(run, _response(status.as_httpx()))
    except HTTPException:
        # Keep the original failure visible when the owner cannot be reached.
        return False


async def reserve_after_run(transport, action):
    try:
        return _reserve(action)
    except HTTPException as exc:
        if exc.detail != "WORKCELL_OCCUPIED" or not await _settle_finished(transport, _workcell()):
            raise
    return _reserve(action)


async def _recover_mtc(transport, path, **kwargs):
    """The console reconciles in place. Physical motor recovery is a separate operation."""
    from experiments.workcell import Busy
    cell = _workcell()
    try:
        owner, session = cell.begin_mtc_recovery()
    except Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    reconciled = False
    try:
        if session:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", session):
                raise HTTPException(409, "Invalid physical run identifier")
            receipt = await transport.request("GET", "/runs/" + session, target="physical")
            run = _response(receipt.as_httpx())
            if (run.get("id") != session or run.get("execution_target") != "physical"
                    or run.get("status") not in {"FAILED", "CANCELED", "SUCCEEDED"}):
                raise HTTPException(409, "The physical task has no terminal result yet")
        response = await transport.request("POST", path, **kwargs)
        if response.status_code == 200:
            data = _response(response.as_httpx(), command=True)
            recovery = data.get("recovery")
            reconciled = (isinstance(recovery, dict) and recovery.get("motion_executed") is False
                          and data.get("active_run") is None)
        return response
    finally:
        cell.finish_mtc_recovery(owner, session, reconciled=reconciled)


async def manual_request(transport, method, path, **kwargs):
    """Only HTTP operator routes use this wrapper. Graph calls already own a ticket."""
    name = path.split("?")[0]
    if kwargs.get("target", "physical") != "physical":
        return await transport.request(method, path, **kwargs)
    entry = None
    if method == "POST" and name == "/runs":
        cell, entry = await reserve_after_run(transport, "rs.run.start")
    elif method == "POST" and name == "/mtc/recover":
        return await _recover_mtc(transport, path, **kwargs)
    elif method == "POST" and name == "/recovery/start":
        cell, entry = _reserve("rs.recovery.start")
    try:
        result = await transport.request(method, path, **kwargs)
    except HTTPException as exc:
        # Only session setup errors prove the command was not sent.
        if entry and exc.status_code in {502, 503}:
            cell.record_manual(entry, {"not_dispatched": True})
        raise
    if entry and result.status_code in {400, 403, 404, 409, 422}:
        cell.record_manual(entry, {"not_dispatched": True})
    elif 200 <= result.status_code < 300 and (entry or name.startswith("/runs") or name == "/recovery"):
        try:
            data = result.as_httpx().json()
        except ValueError:
            return result
        if name == "/recovery":
            _workcell().observe_manual("rs.recovery.status", data)
        elif entry:
            cell.record_manual(entry, data, synchronous=name != "/runs")
        elif isinstance(data, dict):
            if name.startswith("/runs/") and data.get("status") == "FAILED":
                await _settle_finished(transport, _workcell(), data)
            rows = data.get("runs") if name == "/runs" else [data]
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and row.get("id"):
                    if row.get("status") in {"SUCCEEDED", "CANCELED", "CANCELLED"} and _workcell().observe_manual("rs.run.status", row):
                        break
    return result


async def _read(path: str, *, params: dict[str, str] | None = None) -> dict:
    query = '?' + str(httpx.QueryParams(params)) if params else ''
    # Bind the B601 status to the same physical console as the workcell.
    # Without the target header the legacy relay omits the environment.
    options = {"target": "physical"} if path == "/status" else {}
    result = await manual_request(ConsoleTransport(_client), 'GET', path + query, **options)
    return _response(result.as_httpx())


async def _command(request: Request, path: str, payload: dict) -> dict:
    _local_operator(request)
    result = await manual_request(ConsoleTransport(_client), 'POST', path, json_body=payload)
    return _response(result.as_httpx(), command=True)


@router.get("/grasp-target")
async def b601_grasp_target() -> dict[str, str | None]:
    catalog = await _read("/grasp/stls")
    try:
        active_id = catalog["active_id"]
        if not isinstance(catalog["items"], list):
            raise ValueError("Invalid STL catalog")
        if active_id is None:
            return {"name": None}
        if not isinstance(active_id, str) or not active_id:
            raise ValueError("Invalid active STL ID")
        name = next(item["name"] for item in catalog["items"]
                    if isinstance(item, dict) and item.get("id") == active_id)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing STL name")
        return {"name": name}
    except (KeyError, TypeError, ValueError, StopIteration) as exc:
        raise HTTPException(502, "Invalid B601 STL catalog") from exc


@router.get("/connector")
async def b601_connector() -> dict:
    return await _read("/connector")


@router.get("/status")
async def b601_task_console_status(request: Request) -> dict:
    status = await _read("/status")
    status.pop("targets", None)  # keep this single-console endpoint scoped to the chosen backend
    backend = status.get("backend") or {}
    recovery = backend.get("execution_recovery") or {}
    if (recovery.get("state") in {"fault", "ready"} and recovery.get("home_hold") is not True
            and backend.get("environment") == "physical"
            and backend.get("mode") == "planning" and backend.get("busy") is False and not status.get("active_run")):
        from . import owner_status
        service = getattr(request.app.state, "experiment_devices", None)
        if service is not None:
            try:
                owner = service.current()
            except (RuntimeError, AttributeError, LookupError):
                return status
            ctx = getattr(getattr(owner, "_deps", None), "agent_context", None)
            if recovery["state"] == "ready":
                detail = await owner_status.home_note(ctx, status)
                if detail:
                    recovery.update(controller_message=recovery.get("message"), message=detail.pop("note"), **detail)
            elif link := await owner_status.current_recovery(ctx):
                recovery.update(link_recovery=link, controller_message=recovery.get("message"),
                                message=owner_status.recovery_message(link))
    return status


@router.get("/tasks")
async def b601_tasks(archived: Literal["false", "true", "all"] = "false") -> dict:
    return await _read("/tasks", params={"archived": archived})


@router.get("/tasks/{task_id}")
async def b601_task(task_id: _Identifier) -> dict:
    return await _read(f"/tasks/{task_id}")


@router.get("/runs")
async def b601_runs() -> dict:
    return await _read("/runs")


@router.post("/runs")
async def b601_start_run(request: Request, payload: RunRequest) -> dict:
    return await _command(request, "/runs", payload.model_dump())


@router.get("/runs/{run_id}")
async def b601_run(run_id: _Identifier) -> dict:
    return await _read(f"/runs/{run_id}")


@router.post("/runs/{run_id}/cancel")
async def b601_cancel_run(request: Request, run_id: _Identifier) -> dict:
    return await _command(request, f"/runs/{run_id}/cancel", {})
