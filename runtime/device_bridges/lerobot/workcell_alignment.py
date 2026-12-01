"""Relay workcell registration to the Virtual Lab service that owns the layout."""
from asyncio import gather
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

SCENE_URL = "http://127.0.0.1:8795"
TARGETS = ("scale", "printer_left", "printer_right")
router = APIRouter(prefix="/workcell-alignment")


class AlignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    targets: list[Literal["scale", "printer_left", "printer_right"]] = Field(min_length=1, max_length=3)

    @field_validator("targets")
    @classmethod
    def unique_targets(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Select each device once")
        return values


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=SCENE_URL, timeout=4, trust_env=False)


async def _request(client, method, path, **kwargs):
    try:
        response = await client.request(method, path, **kwargs)
    except httpx.RequestError as exc:
        if method == "POST":
            raise HTTPException(504, "측정 접수 결과를 확인할 수 없습니다. 상태를 확인하세요.") from exc
        raise HTTPException(503, "Virtual Lab 환경 서비스에 연결할 수 없습니다.") from exc
    try:
        value = response.json()
        if isinstance(value, dict):
            if response.is_success:
                return value
            if response.status_code in (400, 409):
                raise HTTPException(response.status_code, value.get("error", "측정 요청이 거절됐습니다."))
    except ValueError:
        pass
    raise HTTPException(502, "Virtual Lab 환경 서비스의 응답을 확인할 수 없습니다.")


def _layout(value):
    layout = value.get("layout")
    if (
        not isinstance(layout, dict) or type(layout.get("revision")) is not int
        or not isinstance(value.get("etag"), str) or not isinstance(layout.get("entities"), list)
    ):
        raise HTTPException(502, "Virtual Lab 배치 응답을 확인할 수 없습니다.")
    return layout


def _scene(value):
    if (
        value.get("schema") != "ax4lab.scene.v1" or value.get("frame") != "world"
        or type(value.get("revision")) is not int or not isinstance(value.get("entities"), list)
    ):
        raise HTTPException(502, "Virtual Lab 월드 좌표를 확인할 수 없습니다.")
    return value


@router.get("/scene")
async def alignment_scene(revision: int | None = None):
    """Read the full world-space scene for an independent simulation run."""
    async with _client() as client:
        scene = _scene(await _request(client, "GET", "/api/scene"))
    if revision is not None and revision != scene["revision"]:
        raise HTTPException(409, f"Current workcell revision is {scene['revision']}.")
    return scene


@router.get("")
async def alignment_status():
    async with _client() as client:
        scene, measurement, environments = await gather(
            _request(client, "GET", "/api/scene"),
            _request(client, "GET", "/api/position-update"),
            _request(client, "GET", "/api/environments"),
        )
    revision = _scene(scene)["revision"]
    return {
        "revision": revision,
        "devices": {
            e["id"]: {"world_transform": e["world_transform"], "bed_down_mm": e.get("state", {}).get("bed_down_mm")}
            for e in scene["entities"] if e["id"] in TARGETS
        },
        "job": measurement.get("job"),
        "environments": {
            name: {
                "revision": state.get("revision"),
                "current": state.get("connected") is True and state.get("revision") == revision,
                "state": state.get("state"),
            }
            for name in ("moveit", "isaac")
            for state in (environments.get(name) or {},)
        },
    }


@router.post("", status_code=202)
async def start_alignment(payload: AlignmentRequest):
    async with _client() as client:
        stored = await _request(client, "GET", "/api/layout")
        if _layout(stored)["revision"] != payload.revision:
            raise HTTPException(409, "배치가 변경됐습니다. 최신 배치를 확인한 뒤 측정하세요.")
        return await _request(client, "POST", "/api/position-update",
                              json={"targets": payload.targets, "etag": stored["etag"]})
