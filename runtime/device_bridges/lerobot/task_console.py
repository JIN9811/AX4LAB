"""AX4LAB adapter for the local B601 Tasks catalog and run lifecycle."""
from ipaddress import ip_address
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field

from .workcell_alignment import router as alignment_router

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


async def _read(path: str, *, params: dict[str, str] | None = None) -> dict:
    try:
        async with _client() as client:
            response = await client.get("/api" + path, params=params)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "B601 task console unavailable") from exc
    return _response(response)


async def _command(request: Request, path: str, payload: dict) -> dict:
    _local_operator(request)
    async with _client() as client:
        try:
            session = _response(await client.get("/api/session"))
        except httpx.HTTPError as exc:
            raise HTTPException(503, "B601 task console unavailable") from exc
        token = session.get("token")
        if not isinstance(token, str) or not token.strip():
            raise HTTPException(502, "Invalid B601 task console session")
        try:
            response = await client.post("/api" + path, json=payload, headers={"X-Rebot-Token": token})
        except httpx.HTTPError as exc:
            raise HTTPException(504, "B601 command outcome unavailable. Check run status before retrying.") from exc
    return _response(response, command=True)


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
        name = next(item["name"] for item in catalog["items"] if item["id"] == active_id)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing STL name")
        return {"name": name}
    except (KeyError, TypeError, ValueError, StopIteration) as exc:
        raise HTTPException(502, "Invalid B601 STL catalog") from exc


@router.get("/connector")
async def b601_connector() -> dict:
    return await _read("/connector")


@router.get("/status")
async def b601_task_console_status() -> dict:
    return await _read("/status")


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
