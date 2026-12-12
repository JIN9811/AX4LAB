"""Durable lower bound for optional Live transcript reuse across runs of one session."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path

from fastapi import HTTPException

from orchestrator.experimental_setup import atomic_write_json

MAX_INDEX = (1 << 53) - 1
MAX_RECENT_ROWS = 12
MAX_RECENT_UTF8_BYTES = 8192
MAX_TAIL_BYTES = 64 * 1024


def clear_path(owner):
    session = owner._planning_session_id
    if not isinstance(session, str) or not session:
        raise HTTPException(409, "No active Live session.")
    # Execution can acquire a new run ID while retaining the original conversation.
    key = sha256(session.encode()).hexdigest()
    return owner._planning_transcript_path().with_name(f".live-context-{key}.json")


@contextmanager
def locked(path, *, editing):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a+b")
    except OSError as exc:
        raise HTTPException(409, "The session context lock is unavailable.") from exc
    with stream:
        try:
            fcntl.flock(stream, (fcntl.LOCK_EX if editing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HTTPException(409, "A context edit or delivery is in progress. Refresh and retry.") from exc
        except OSError as exc:
            raise HTTPException(409, "The session context lock is unavailable.") from exc
        yield stream


def conversation(owner, *, editing=False):
    return locked(clear_path(owner).with_suffix(".lock"), editing=editing)


def floor(owner):
    path = clear_path(owner)
    try:
        try:
            with path.open("rb") as stream:
                raw = stream.read(129)
        except FileNotFoundError:
            try:
                with path.with_suffix(".lock").open("rb") as stream:
                    initialized = stream.read(1)
            except FileNotFoundError:
                initialized = b""
            if initialized:
                raise ValueError
            return 0
        if len(raw) > 128:
            raise ValueError
        record = json.loads(raw)
        if not isinstance(record, dict) or set(record) != {"from_index"}:
            raise ValueError
        value = record["from_index"]
        if type(value) is not int or not 1 <= value <= MAX_INDEX:
            raise ValueError
        return value
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "The saved context boundary cannot be verified.") from exc


def reusable_rows(owner, rows, *, first=None):
    if not rows or not owner._planning_session_id:
        return []
    if first is None:
        first = floor(owner)
    if not first:
        return rows
    return [row for row in rows if isinstance(row, dict) and type(row.get("transcript_index")) is int
            and row["transcript_index"] >= first]


def model_rows(owner, rows):
    """UI transcripts may span runs; model inputs must not cross Live destinations."""
    from agents.base_agent import live_route
    route = live_route()
    revision = route["route_revision"] if route else None
    return [
        row for row in reusable_rows(owner, rows)
        if isinstance(row, dict) and not row.get("memory_management")
        and row.get("live_route_revision") == revision
        and (not route or row.get("live_run_id") == owner._state.run_id)
    ]


def verify_cursor(owner, expected):
    if expected != owner._planning_message_total or not expected:
        raise HTTPException(409, "The conversation changed or is empty. Refresh before clearing.")
    try:
        with owner._planning_transcript_path().open("rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            size = min(end, 1024)
            while size:
                stream.seek(end - size)
                tail = stream.read(size)
                if not tail.endswith(b"\n"):
                    raise ValueError
                start = tail.rfind(b"\n", 0, len(tail) - 1) + 1
                if start or size == end:
                    break
                if size == MAX_TAIL_BYTES:
                    raise ValueError
                size = min(size * 2, end, MAX_TAIL_BYTES)
            else:
                raise ValueError
        row = json.loads(tail[start:-1])
        latest = owner._planning_messages[-1]
        if (not isinstance(row, dict) or type(row.get("transcript_index")) is not int
                or row["transcript_index"] != expected - 1 or not row.get("message_id") or row != latest):
            raise ValueError
    except (ValueError, IndexError, OSError) as exc:
        raise HTTPException(409, "The saved conversation cursor cannot be confirmed. Context was kept.") from exc


def persist(path, record):
    try:
        atomic_write_json(path, record)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise HTTPException(409, "The context update could not be confirmed. Refresh before retrying.") from exc


def save_floor(count, lock):
    # Pin the write to the locked session even if another window selects a new one.
    persist(Path(lock.name).with_suffix(".json"), {"from_index": count})
    # Distinguish a never-cleared session from a lost checkpoint after a successful clear.
    try:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b"1")
            lock.flush()
            os.fsync(lock.fileno())
    except OSError as exc:
        raise HTTPException(409, "The saved clear could not be confirmed. Refresh before retrying.") from exc
