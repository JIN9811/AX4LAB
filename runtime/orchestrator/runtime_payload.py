"""Bounded event payloads and runtime memory housekeeping."""

from __future__ import annotations

import ctypes
import gc
import os
from typing import Any, Awaitable, Callable


EventCallback = Callable[[dict[str, Any]], Awaitable[None] | None]
RUNTIME_ARTIFACT_COPY_LIMIT_BYTES = 50 * 1024 * 1024
RUNTIME_PAYLOAD_MAX_DEPTH = 8
RUNTIME_PAYLOAD_LIST_LIMIT = 80
RUNTIME_PAYLOAD_STRING_LIMIT = 3000
RUNTIME_PAYLOAD_LARGE_KEYS = {
    "raw_trace",
    "raw_events",
    "source_stage_context",
    "full_context",
    "full_payload",
    "raw_input_sidecar",
    "canonical_curve",
    "mesh_vertices",
    "mesh_faces",
    "stl_text",
    "stl_bytes",
}


def compact_runtime_payload(value: Any, *, depth: int = 0, seen: set[int] | None = None) -> Any:
    """Return a recursion-safe, UI-sized runtime payload for in-memory state/events."""
    if seen is None:
        seen = set()
    if depth >= RUNTIME_PAYLOAD_MAX_DEPTH:
        if isinstance(value, dict):
            return {"_truncated": "depth_limit", "keys": list(value.keys())[:24]}
        if isinstance(value, (list, tuple, set)):
            return {"_truncated": "depth_limit", "items": len(value)}
        text = str(value)
        return text[:RUNTIME_PAYLOAD_STRING_LIMIT] + "..." if len(text) > RUNTIME_PAYLOAD_STRING_LIMIT else value
    if isinstance(value, dict):
        obj_id = id(value)
        if obj_id in seen:
            return {"_omitted": "recursive_ref", "type": type(value).__name__}
        seen.add(obj_id)
        try:
            compact: dict[str, Any] = {}
            for key, child in value.items():
                key_text = str(key)
                if key_text in RUNTIME_PAYLOAD_LARGE_KEYS:
                    compact[key_text] = {
                        "_omitted": "large_runtime_payload",
                        "type": type(child).__name__,
                        "items": len(child) if isinstance(child, (dict, list, tuple, set)) else None,
                    }
                    continue
                compact[key_text] = compact_runtime_payload(child, depth=depth + 1, seen=seen)
            return compact
        finally:
            seen.remove(obj_id)
    if isinstance(value, (list, tuple, set)):
        obj_id = id(value)
        if obj_id in seen:
            return {"_omitted": "recursive_ref", "type": type(value).__name__}
        seen.add(obj_id)
        try:
            seq = list(value)
            items = [compact_runtime_payload(item, depth=depth + 1, seen=seen) for item in seq[:RUNTIME_PAYLOAD_LIST_LIMIT]]
            if len(seq) > RUNTIME_PAYLOAD_LIST_LIMIT:
                items.append({"_truncated_items": len(seq) - RUNTIME_PAYLOAD_LIST_LIMIT})
            return items
        finally:
            seen.remove(obj_id)
    if isinstance(value, str) and len(value) > RUNTIME_PAYLOAD_STRING_LIMIT:
        return value[:RUNTIME_PAYLOAD_STRING_LIMIT] + "..."
    return value


def trim_runtime_memory() -> None:
    """Release Python/c-lib heap pages after mesh/FEM/BO-heavy runtime stages."""
    try:
        gc.collect()
    except Exception:
        return
    if os.name != "posix":
        return
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        return
