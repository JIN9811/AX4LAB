"""Once-only runtime handoff records."""
from copy import deepcopy
import json


def handoff_checkpoint(metadata: dict, key: str, *, action: str, payload: dict | None = None) -> dict:
    """Reserve/hold/consume a JSON result without ever reopening a consumed effect.

    The synchronous mutation is atomic within the controller's serialized event
    loop. Persistence follows the existing state/archive boundary, not a second
    storage or execution system. ``prepare`` without payload explicitly resumes
    review of a deferred result, retaining its completed-owner payload.
    """
    if not isinstance(key, str) or not key or action not in {"read", "prepare", "defer", "consume"}:
        raise ValueError("Invalid checkpoint key or action")
    if payload is not None:
        if not isinstance(payload, dict):
            raise ValueError("Checkpoint payload must be a JSON object")
        json.dumps(payload, allow_nan=False)
        payload = deepcopy(payload)
    records = metadata.setdefault("orchestrator_checkpoints", {})
    record = records.get(key)
    consume_now = False
    if action == "prepare" and (record or {}).get("status") != "consumed":
        record = records.setdefault(key, {"payload": {}, "revision": 0})
        if payload is not None:
            record["payload"].update(payload)
        record.update(status="prepared", revision=record["revision"] + 1)
    elif action == "defer" and record and record.get("status") != "consumed":
        record.update(status="deferred", wait=payload or {}, revision=record["revision"] + 1)
    elif action == "consume" and record and record.get("status") == "prepared":
        record.update(status="consumed", revision=record["revision"] + 1)
        consume_now = True
    return {**_expanded(deepcopy(record or {})), "consume_now": consume_now}


def compact_consumed(metadata, *, keep=24):
    """Seal older consumed payloads, keeping the once-only key and revision in memory.

    The compressed field is private and redacted by the normal archive writer.
    The original stage archives retain their own evidence. Checkpoint reads
    restore the full value from the state, without a device or file lookup.
    """
    import base64
    import hashlib
    import zlib

    records = metadata.get("orchestrator_checkpoints") or {}
    protected = {str((metadata.get(k) or {}).get("key")) for k in (
        "orchestrator_planning_boundary", "orchestrator_incoming_handoff")}
    candidates = [(k, v) for k, v in records.items() if k not in protected
                  and v.get("status") == "consumed" and "payload_secret" not in v]
    packed = []
    for key, record in candidates[:-max(1, keep)]:
        payload = record.get("payload") or {}
        try:
            raw = json.dumps(payload, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode()
        except (TypeError, ValueError, OverflowError):
            continue
        if len(raw) < 2048:
            continue
        encoded = base64.b64encode(zlib.compress(raw, 3)).decode("ascii")
        summary = {k: payload[k] for k in ("stage", "next_stage") if k in payload}
        item = dict(record, payload=summary, payload_bytes=len(raw),
                    payload_sha256=hashlib.sha256(raw).hexdigest(), payload_secret=encoded)
        packed.append((key, record, item))
    return packed


def _expanded(record):
    if "payload_secret" not in record:
        return record
    import base64
    import hashlib
    import zlib

    packed = record.pop("payload_secret")
    stream = zlib.decompressobj()
    raw = stream.decompress(base64.b64decode(packed, validate=True), record.pop("payload_bytes") + 1)
    if not stream.eof or hashlib.sha256(raw).hexdigest() != record.pop("payload_sha256"):
        raise ValueError("Incomplete handoff checkpoint")
    record["payload"] = json.loads(raw)
    return record
