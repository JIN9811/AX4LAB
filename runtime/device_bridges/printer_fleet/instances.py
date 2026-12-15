"""Local printer identity. Labels and manufacturing presets are never transport selectors."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

LAN = "bambu_lan_v1"


def adapter_for(protocol: str) -> type:
    if protocol != LAN:
        raise ValueError("Unregistered printer protocol")
    from .bridge import BambuConnectionMemory
    return BambuConnectionMemory


def checked_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", value):
        raise ValueError("Invalid printer ID")
    return value


def private_json(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        try:
            json.dump(value, out, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def identity(serial: str) -> str:
    serial = str(serial or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,80}", serial):
        raise ValueError("A valid printer serial is required")
    return hashlib.sha256(serial.encode()).hexdigest()


class InstanceStore:
    def __init__(self, root: Path, configured=None):
        self.root = Path(root)
        self.directory = self.root / "printers"
        self.index = self.directory / "instances.json"
        self.configured = configured or {}

    @contextmanager
    def locked(self):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.directory / ".lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def records(self):
        if not self.index.exists():
            return {}
        records = json.loads(self.index.read_text())
        if not isinstance(records, dict):
            raise ValueError("Invalid printer registry")
        return records

    def get(self, profile_id: str) -> dict:
        return self.records()[checked_id(profile_id)]

    def public_profiles(self) -> list[dict]:
        return list(self.records().values())

    def path(self, key):
        if key in self.configured:
            return self.configured[key].connection_memory_path
        return self.directory / checked_id(key) / "connection.json"

    def validate_unique(self, record, *, exclude=None):
        serial = identity(record.get("serial"))
        host = str(record.get("host") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", host):
            raise ValueError("Invalid printer host")
        rows = self.records()
        for key in sorted(set(rows) | set(self.configured)):
            if key == exclude:
                continue
            existing = adapter_for(LAN)(self.path(key)).load()
            if ((existing.get("serial") and identity(existing["serial"]) == serial)
                    or str(existing.get("host", "")).strip().lower() == host):
                label = rows.get(key, {}).get("label") or getattr(self.configured.get(key), "label", key)
                raise ValueError(f"Printer already registered: {label}. Open the existing registration.")

    def register(self, record: dict) -> str:
        protocol = record.get("protocol")
        adapter = adapter_for(protocol)
        label = str(record.get("label") or "").strip() or str(record.get("printer_name") or "").strip()
        if not label or len(label) > 100:
            raise ValueError("Printer label required")
        key = "printer_" + uuid.uuid4().hex[:16]
        with self.locked():
            rows = self.records()
            self.validate_unique(record)
            read_only = record.get("read_only") is True
            rows[key] = dict(profile_id=key, label=label, protocol=protocol,
                             read_only=read_only, enabled=not read_only,
                             verified=False, revision=1, station=str(record.get("station") or "").strip(),
                             priority=int(record.get("priority", 10)))
            adapter(self.path(key)).save_from_payload(record)
            private_json(self.index, rows)
        return key
