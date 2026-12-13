"""Single operator, direct localhost only. No model, tool or execution bindings."""
from contextlib import closing
import ipaddress
import json
import sqlite3
import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from knowledge.credential_guard import admit_credential_free_text


class TextRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


Scope = Annotated[str, Field(min_length=1, max_length=640)]
Label = Annotated[str, Field(max_length=128)]


class Pair(TextRecord):
    question: str = Field(max_length=2000)
    answer: str = Field(max_length=6000)
    scope: Scope


class Brief(TextRecord):
    goal: str = Field(default="", max_length=2000)
    conditions: str = Field(default="", max_length=1200)
    references: str = Field(default="", max_length=600)
    unknowns: str = Field(default="", max_length=600)
    steps: list[Annotated[str, Field(max_length=600)]] = Field(default_factory=list, max_length=12)


class Metric(TextRecord):
    metric: Label
    unit: Label


class Alternative(TextRecord):
    name: str = Field(max_length=36)
    review_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    revision: int = Field(ge=0)
    provider: Literal["openai", "vllm"] | None = None
    stage_path: list[Label] = Field(max_length=64)
    holds: list[Label] = Field(max_length=64)
    metrics: list[Metric] = Field(max_length=4)
    clarifications: int = Field(ge=0)
    author_ms: int | None = None
    validation_ms: int | None = None
    conditions: list[Annotated[str, Field(max_length=256)]] = Field(default_factory=list, max_length=32)


class Snapshot(TextRecord):
    scope: Scope
    draft: str = Field(default="", max_length=2000)
    brief: Brief | None = None
    suggestions: list[Brief] = Field(default_factory=list, max_length=6)
    alternatives: list[Alternative] = Field(default_factory=list, max_length=6)


class Command(TextRecord):
    action: Literal["list", "read", "save", "delete"]
    id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    revision: int = Field(default=0, ge=0, lt=2**53)
    snapshot: Snapshot | None = None
    append: list[Pair] = Field(default_factory=list, max_length=8)


def check_text(value):
    if isinstance(value, str):
        admit_credential_free_text(value)
    elif isinstance(value, (list, dict)):
        for child in value.values() if isinstance(value, dict) else value:
            check_text(child)


def _process(root, command):
    folder = root / "private_live_chat"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(folder / "threads.sqlite3", timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS thread (
            id TEXT PRIMARY KEY, revision INTEGER NOT NULL, touched INTEGER NOT NULL,
            title TEXT NOT NULL, snapshot TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS turn (
            seq INTEGER PRIMARY KEY, thread_id TEXT REFERENCES thread(id) ON DELETE CASCADE,
            payload TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS turns_by_thread ON turn(thread_id,seq)")
        if command.action == "list":
            return {"threads": [dict(row) for row in db.execute(
                "SELECT id,title,revision,touched FROM thread ORDER BY touched DESC")]}
        write = command.action != "read"
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        key = command.id
        row = db.execute("SELECT * FROM thread WHERE id=?", (key,)).fetchone()
        if command.action == "read":
            if not row:
                raise HTTPException(404, "Conversation no longer exists.")
            return {"id":key, "revision":row["revision"], "snapshot":json.loads(row["snapshot"]),
                    "turns":[json.loads(item[0]) for item in db.execute(
                        "SELECT payload FROM turn WHERE thread_id=? ORDER BY seq", (key,))]}
        if (key and not row) or command.revision != (row["revision"] if row else 0):
            raise HTTPException(409, "This conversation changed in another window. Save a copy or reopen it.")
        if command.action == "delete":
            if not key:
                raise ValueError
            db.execute("DELETE FROM thread WHERE id=?", (key,))
            return {"deleted":True}
        if command.snapshot is None:
            raise ValueError
        if not key and db.execute("SELECT count(*) FROM thread").fetchone()[0] >= 200:
            raise HTTPException(409, "Conversation limit reached. Delete an old conversation first.")
        key = key or uuid4().hex
        snap = command.snapshot
        first = db.execute("SELECT payload FROM turn WHERE thread_id=? ORDER BY seq LIMIT 1", (key,)).fetchone()
        title = (json.loads(first[0])["question"] if first else
                 command.append[0].question if command.append else
                 (snap.brief and snap.brief.goal) or snap.draft or "Research brief")
        revision = command.revision + 1
        db.execute("""INSERT INTO thread VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   revision=excluded.revision,touched=excluded.touched,title=excluded.title,snapshot=excluded.snapshot""",
                   (key, revision, time.time_ns() // 1_000_000, " ".join(title.split())[:80], snap.model_dump_json()))
        db.executemany("INSERT INTO turn(thread_id,payload) VALUES(?,?)",
                       [(key, pair.model_dump_json()) for pair in command.append])
        return {"id":key, "revision":revision}


def register(router, get_owner):
    @router.post("/api/planning/chat/threads")
    async def threads(request: Request):
        try:
            direct = (request.client and ipaddress.ip_address(request.client.host).is_loopback
                      and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
                      and request.headers.get("origin") == f"{request.url.scheme}://{request.url.netloc}"
                      and not any(h == "forwarded" or h.startswith("x-forwarded-") for h in request.headers))
        except ValueError:
            direct = False
        if not direct:
            raise HTTPException(403, "Saved conversations require direct localhost access.")
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 512_000:
                raise HTTPException(413, "Conversation update too large.")
            raw.extend(part)
        try:
            command = Command.model_validate_json(raw)
            check_text(command.model_dump())
            result = await run_in_threadpool(_process, get_owner()._paths.memory_root, command)
            return JSONResponse(result, headers={"Cache-Control":"no-store"})
        except (ValueError, RecursionError):
            raise HTTPException(422, "Check field limits and remove credentials. Nothing saved.") from None
        except (OSError, sqlite3.Error):
            raise HTTPException(503, "Chat storage unavailable. Keep this tab open and retry.") from None
