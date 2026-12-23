"""Process-safe local persistence for the knowledge mirror and its outbox."""
from __future__ import annotations

import fcntl
from functools import wraps
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def serialized(lock_path):
    """Protect a full read-modify-write operation across instances and processes."""
    def decorate(operation):
        @wraps(operation)
        def locked(self, *args, **kwargs):
            with lock_path(self).open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                return operation(self, *args, **kwargs)
        return locked
    return decorate


def fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_json_atomic(path: Path, payload: dict, *, pretty: bool = False) -> None:
    options = (dict(indent=2, ensure_ascii=False, default=str) if pretty
               else dict(sort_keys=True, separators=(",", ":")))
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False, suffix=".tmp") as handle:
        temp_path = Path(handle.name)
        try:
            json.dump(payload, handle, **options)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temp_path, path)
            fsync_directory(path.parent)
        finally:
            temp_path.unlink(missing_ok=True)
