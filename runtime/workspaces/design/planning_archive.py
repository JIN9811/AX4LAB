"""Publish a sealed planning result atomically at the existing specimen archive path."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path

SEAL = "planning_publication"


def _verify(directory, spec):
    stored = json.loads((directory / "experiment_spec.json").read_bytes())
    if stored != spec:
        raise ValueError("Another planning specification already occupies this specimen")
    checks = {"specimen.stl": spec["geometry_receipt"]["artifacts"]["stl"]["sha256"],
              "specimen_preview.png": spec["geometry_result"]["render_receipt"]["image_sha256"]}
    for name, expected in checks.items():
        with (directory / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Published planning artifact changed")


def write_archive(destination, spec, write, *, publication=None):
    """Serialize writers per run. Expose the three sealed files in one rename."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if publication is not None:
            spec[SEAL] = publication
        if SEAL not in spec:
            existing = destination / "experiment_spec.json"
            if existing.is_file() and SEAL in json.loads(existing.read_bytes()):
                raise ValueError("An approved planning publication already owns this specimen")
            write(destination)
            return
        if destination.exists():
            _verify(destination, spec)
            os.fsync(fd)
            return
        if publication is None:
            raise ValueError("Creating a sealed archive requires the approved Design owner")
        with tempfile.TemporaryDirectory(prefix=".publication-", dir=destination.parent) as staging:
            folder = Path(staging) / "specimen"
            write(folder)
            _verify(folder, spec)
            for file in folder.iterdir():
                with file.open("rb") as stream:
                    os.fsync(stream.fileno())
            inner = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(inner)
            finally:
                os.close(inner)
            os.rename(folder, destination)
            os.fsync(fd)
    finally:
        os.close(fd)
