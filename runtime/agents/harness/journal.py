"""Append-only, metadata-only evidence. Reading the journal never creates work."""

from __future__ import annotations

import hashlib
import errno
import json
import os
import re
import stat
from pathlib import Path


TERMINAL = frozenset({"completed", "failed", "cancelled"})
_FILE = re.compile(r"tasks-[0-9a-f]{64}\.jsonl")


def _open_directory(directory: Path, *, create=False) -> int:
    """Walk by directory descriptors: never create/read through a redirected ancestor."""
    path = directory.absolute()
    if ".." in path.parts:
        raise ValueError("Unsafe journal directory")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=current)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, mode=0o700, dir_fd=current)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=current)
            os.close(current)
            current = child
        return current
    except BaseException:
        os.close(current)
        raise


def _events(directory_fd: int):
    for name in sorted(os.listdir(directory_fd)):
        if not _FILE.fullmatch(name):
            continue
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                continue
            raise
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Invalid task journal file")
            for line in stream:
                # Only newline-terminated records were committed. A new writer
                # truncates any partial final record before it appends.
                if line.endswith(b"\n"):
                    yield json.loads(line)


def load_task_snapshots(directory: Path) -> list[dict]:
    latest = {}
    try:
        fd = _open_directory(directory)
    except FileNotFoundError:
        return []
    try:
        for event in _events(fd):
            latest[event["task_id"]] = event
    finally:
        os.close(fd)
    records = sorted(latest.values(), key=lambda r: r["sequence"])
    for record in records:
        if record["status"] not in TERMINAL:
            record["status"] = "interrupted"
    return records


class Journal:
    """One sequence allocator per journal directory, on the scheduler's loop."""

    def __init__(self, directory: Path):
        self.directory = directory
        self._fd = _open_directory(directory, create=True)
        try:
            self.sequence = max((r["sequence"] for r in _events(self._fd)), default=0)
        except BaseException:
            self.close()
            raise

    def close(self):
        os.close(self._fd)

    def append(self, metadata: dict) -> dict:
        identity = json.dumps([metadata["run_id"], metadata["invocation_id"]]).encode()
        name = f"tasks-{hashlib.sha256(identity).hexdigest()}.jsonl"
        # A journal reference in a report must still identify the original directory.
        current = _open_directory(self.directory)
        try:
            if not os.path.samestat(os.fstat(self._fd), os.fstat(current)):
                raise OSError("Task journal directory changed")
        finally:
            os.close(current)
        self.sequence += 1
        event = {**metadata, "sequence": self.sequence}
        raw = json.dumps(event, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        fd = os.open(name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=self._fd)
        with os.fdopen(fd, "r+b") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Invalid task journal file")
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
