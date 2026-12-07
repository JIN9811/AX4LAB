"""Append-only, metadata-only evidence. Reading the journal never creates work."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path


TERMINAL = frozenset({"completed", "failed", "cancelled"})
_FILE = re.compile(r"tasks-[0-9a-f]{64}\.jsonl")


def _events(directory: Path):
    for path in sorted(directory.glob("tasks-*.jsonl")):
        if not _FILE.fullmatch(path.name) or path.is_symlink():
            continue
        with path.open("rb") as stream:
            for line in stream:
                # Only newline-terminated records were committed. A new writer
                # truncates any partial final record before it appends.
                if line.endswith(b"\n"):
                    yield json.loads(line)


def load_task_snapshots(directory: Path) -> list[dict]:
    latest = {}
    for event in _events(directory):
        latest[event["task_id"]] = event
    records = sorted(latest.values(), key=lambda r: r["sequence"])
    for record in records:
        if record["status"] not in TERMINAL:
            record["status"] = "interrupted"
    return records


class Journal:
    """One sequence allocator per journal directory, on the scheduler's loop."""

    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.sequence = max((r["sequence"] for r in _events(directory)), default=0)

    def append(self, metadata: dict) -> dict:
        identity = json.dumps([metadata["run_id"], metadata["invocation_id"]]).encode()
        name = f"tasks-{hashlib.sha256(identity).hexdigest()}.jsonl"
        path = self.directory / name
        self.sequence += 1
        event = {**metadata, "sequence": self.sequence}
        raw = json.dumps(event, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+b") as stream:
            end = stream.seek(0, os.SEEK_END)
            if end:
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    # Crash tail only; do not touch committed lines.
                    while end > 0:
                        start = max(0, end - 8192)
                        stream.seek(start)
                        last = stream.read(end - start).rfind(b"\n")
                        if last >= 0:
                            end = start + last + 1
                            break
                        end = start
                    stream.truncate(end)
            stream.seek(0, os.SEEK_END)
            stream.write(raw)
        return event
