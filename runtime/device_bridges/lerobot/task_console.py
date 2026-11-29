"""Read the selected B601 grasp target from the local task console."""
import httpx
from fastapi import APIRouter, HTTPException


CONSOLE_URL = "http://127.0.0.1:8787"
router = APIRouter()


@router.get("/api/lerobot/b601/grasp-target")
async def b601_grasp_target() -> dict[str, str | None]:
    try:
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            response = await client.get(f"{CONSOLE_URL}/api/grasp/stls")
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "B601 task console unavailable") from exc

    try:
        catalog = response.json()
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
