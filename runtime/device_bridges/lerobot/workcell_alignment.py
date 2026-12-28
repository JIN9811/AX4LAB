"""Relay workcell registration to the Virtual Lab service that owns the layout."""
from asyncio import gather
from math import isfinite
from time import time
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
    bed_revision: int | None = Field(default=None, ge=0)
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
            raise HTTPException(504, "Could not confirm the measurement request. Check its status before retrying.") from exc
        raise HTTPException(503, "Cannot connect to the Virtual Lab scene service.") from exc
    try:
        value = response.json()
        if isinstance(value, dict):
            if response.is_success:
                return value
            if response.status_code in (400, 409):
                raise HTTPException(response.status_code, value.get("error", "Measurement request rejected."))
    except ValueError:
        pass
    raise HTTPException(502, "Invalid Virtual Lab scene response.")


def _layout(value):
    layout = value.get("layout")
    if (
        not isinstance(layout, dict) or type(layout.get("revision")) is not int
        or not isinstance(value.get("etag"), str) or not isinstance(layout.get("entities"), list)
    ):
        raise HTTPException(502, "Invalid Virtual Lab layout response.")
    return layout


def _scene(value):
    if (
        value.get("schema") != "ax4lab.scene.v1" or value.get("frame") != "world"
        or type(value.get("revision")) is not int or not isinstance(value.get("entities"), list)
    ):
        raise HTTPException(502, "Virtual Lab world coordinates are unavailable.")
    return value


@router.get("/joints")
async def workcell_joints():
    """Expose the same measured B601 sample as Virtual Lab, without opening a robot session."""
    async with _client() as client:
        sample = (await _request(client, "GET", "/api/live", timeout=1.5)).get("joints")
    if not isinstance(sample, dict):
        return {"state": "unavailable"}
    stamp, names, positions = (sample.get(k) for k in ("timestamp", "names", "positions"))
    if type(stamp) not in (int, float) or not isfinite(stamp) or not -1 <= time() - stamp <= 2:
        return {"state": "stale"}
    if not isinstance(names, list) or not isinstance(positions, list) or len(names) != len(positions):
        return {"state": "unavailable"}
    values = {k: v for k, v in zip(names, positions) if isinstance(k, str)
              and type(v) in (int, float) and isfinite(v)}
    arms = {}
    for side in ("left", "right"):
        joints = [values.get(f"{side}_joint{i}") for i in range(1, 7)]
        if None not in joints:
            arms[side] = {"angles_rad": joints, "jaw_travel_m": [
                values.get(f"{side}_gripper_joint{i}") for i in (1, 2)]}
    return {"state": "streaming" if arms else "unavailable", "timestamp": stamp, "arms": arms}


@router.get("/scene")
async def alignment_scene(revision: int | None = None, bed_revision: int | None = None):
    """Read the full world-space scene for an independent simulation run."""
    async with _client() as client:
        scene = _scene(await _request(client, "GET", "/api/scene"))
    if revision is not None and revision != scene["revision"]:
        raise HTTPException(409, f"Current workcell revision is {scene['revision']}.")
    if bed_revision is not None and bed_revision != scene.get("bed_revision", 0):
        raise HTTPException(409, f"Current printer-bed revision is {scene.get('bed_revision', 0)}.")
    return scene


@router.get("/beds")
async def alignment_beds():
    async with _client() as client:
        scene = _scene(await _request(client, "GET", "/api/scene"))
    return {
        "bed_revision": scene.get("bed_revision", 0),
        "beds": {
            entity["id"]: {
                "bed_down_mm": entity.get("state", {}).get("bed_down_mm"),
                "bed_offset_m": entity["bed_offset_m"],
                **scene.get("bed_tracking", {}).get(entity["id"], {"state": "holding"}),
            }
            for entity in scene["entities"] if entity.get("asset") == "printer"
        },
    }


def _environment_state(state, revision, bed_revision):
    connected = state.get("connected") is True
    applying_beds = state.get("state") == "pending" and state.get("message") == "Applying printer beds"
    applied_beds = state.get("bed_revision", 0)
    return {
        "revision": state.get("revision"),
        "bed_revision": applied_beds,
        "current": (connected or applying_beds) and state.get("revision") == revision,
        "beds_current": connected and state.get("revision") == revision and applied_beds == bed_revision,
        "state": state.get("state"),
    }


@router.get("")
async def alignment_status():
    async with _client() as client:
        scene, measurement, environments = await gather(
            _request(client, "GET", "/api/scene"),
            _request(client, "GET", "/api/position-update"),
            _request(client, "GET", "/api/environments"),
        )
    revision = _scene(scene)["revision"]
    bed_revision = scene.get("bed_revision", 0)
    return {
        "revision": revision,
        "bed_revision": bed_revision,
        "devices": {
            e["id"]: {
                "world_transform": e["world_transform"],
                "bed_down_mm": e.get("state", {}).get("bed_down_mm"),
                "bed_tracking": scene.get("bed_tracking", {}).get(e["id"]),
            }
            for e in scene["entities"] if e["id"] in TARGETS
        },
        "job": measurement.get("job"),
        "environments": {
            name: _environment_state(environments.get(name) or {}, revision, bed_revision)
            for name in ("moveit", "isaac")
        },
    }


@router.post("", status_code=202)
async def start_alignment(payload: AlignmentRequest):
    async with _client() as client:
        stored = await _request(client, "GET", "/api/layout")
        layout = _layout(stored)
        if (layout["revision"] != payload.revision or payload.bed_revision is not None
                and layout.get("bed_revision", 0) != payload.bed_revision):
            raise HTTPException(409, "The layout or bed changed. Refresh before measuring again.")
        return await _request(client, "POST", "/api/position-update",
                              json={"targets": payload.targets, "etag": stored["etag"]})
