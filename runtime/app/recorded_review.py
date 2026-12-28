"""Native question answering over a single operator-selected, recorded cycle."""

from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from agents.harness.native_gateway import Inference
from agents.harness.native_session import review_cycle
from agents.harness.profiles import compile_profiles
from app.workcell_hud import load_record, project
from mcp_tools.recorded_review import create_server


class ReviewQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1)
    cycle: int = Field(gt=0, strict=True)


async def answer_recorded(root, run_id, body, connection):
    try:
        inference = await connection()
    except (ValueError, RuntimeError, OSError):
        raise HTTPException(503, "Select a connected local inference model.") from None
    try:
        return await review_cycle(
            root, run_id, body.cycle, body.question, inference, load_record=load_record
        )
    except (ValueError, FileNotFoundError, RecursionError):
        raise HTTPException(404, "Cycle not recorded.") from None
    except TimeoutError:
        raise HTTPException(504, "Recorded review timed out.") from None
    except ImportError:
        raise HTTPException(503, "Install the native-review extra for recorded reviews.") from None
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None


def recorded_review_router(
    root: Path, connection: Callable[[], Awaitable[Inference]], state=lambda: None
):
    router = APIRouter()

    @router.get("/api/virtual-lab/monitor")
    def monitor(response: Response):
        """Follow the active run from the stand-alone workcell without reading the full session."""
        response.headers["Cache-Control"] = "private, no-store"
        owner = state()
        stage = getattr(owner, "stage", "idle")
        if getattr(stage, "value", stage) in ("idle", "complete") or not getattr(owner, "run_id", None):
            return {"scope": "idle"}
        run_id = owner.run_id
        try:
            result = project(root, run_id, None, owner)
        except (ValueError, OSError, RecursionError, TypeError):
            raise HTTPException(404, "No cycle evidence available.") from None
        if state() is not owner or owner.run_id != run_id or result["scope"] != "live":
            return {"scope": "idle"}
        mode = getattr(owner, "mode", None)
        return {**result, "mode": getattr(mode, "value", mode)}

    @router.get("/api/virtual-lab/hud")
    def hud(run_id: str, response: Response, cycle: int | None = None):
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return project(root, run_id, cycle, state())
        except (ValueError, OSError, RecursionError, TypeError):
            raise HTTPException(404, "No cycle evidence available.") from None

    @router.get("/api/workbench/recorded/catalog")
    async def discovery():
        profiles = compile_profiles()
        tools = tuple(p.tool for p in profiles.values())
        try:
            server = create_server({}, tools, {})
        except ImportError:
            raise HTTPException(503, "Install the native-review extra.") from None
        schemas = {row.name: row.inputSchema for row in await server.list_tools()}
        return {
            "scope": "recorded",
            "tools": [
                {
                    "owner": t.owner,
                    "version": profiles[t.owner].version,
                    "id": t.owner + "." + t.name,
                    "name": t.name,
                    "card": t.card,
                    "description": t.description,
                    "inputSchema": schemas[t.name],
                }
                for t in tools
                if t.name in schemas
            ],
            "resources": [str(row.uri) for row in await server.list_resources()],
        }

    @router.post("/api/workbench/recorded/{run_id}/turns")
    async def turn(run_id: str, body: ReviewQuestion, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return await answer_recorded(root, run_id, body, connection)

    return router
