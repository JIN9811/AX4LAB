"""Bind UTM handoff evidence to a single authenticated Windows command."""
import hashlib
import json
import re
from typing import Any

IDENTITY = ("run_id", "sequence_id", "specimen_id", "program_id")
OPTIONAL_IDENTITY = ("payload_sha256", "request_id", "execution_id")
PROOF_FIELDS = (*IDENTITY, "path", "auth_ok", "at", "status", "audit_kind", *OPTIONAL_IDENTITY)


def worker_request(command: dict[str, Any]) -> dict[str, str]:
    """Mirror the Windows helper's public /execute event, without copying the command into a receipt."""
    public = {str(k): v for k, v in command.items()
              if not any(part in str(k).lower() for part in ("token", "password", "secret", "auth", "credential"))}
    encoded = json.dumps(public, ensure_ascii=True, sort_keys=True, default=str).encode("utf-8")
    return {**{key: str(public.get(key) or "") for key in IDENTITY},
            "payload_sha256": hashlib.sha256(encoded).hexdigest()}


def worker_expectation(result: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """Separate local once-only claims from IDs emitted by the Windows worker."""
    identity = dict(expected)
    remote = {key: result[key] for key in OPTIONAL_IDENTITY if result.get(key)}
    request = result.get("dispatch_request")
    if "dispatch_request" in result:
        # A local claim is never proof. Bind every field to the original POST,
        # including its digest, then still require an authenticated worker row.
        if (not isinstance(request, dict) or result.get("dispatch_replayed") is not False
                or not result.get("execution_id")
                or not isinstance(request.get("payload_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", request["payload_sha256"])):
            return {**identity, "dispatch_conflict": True}
        remote.pop("execution_id", None)
        if result.get("worker_execution_id"):
            remote["execution_id"] = result["worker_execution_id"]
        for key in (*IDENTITY, "payload_sha256"):
            value = request.get(key)
            if (not isinstance(value, str) or not value.strip()
                    or ((key in IDENTITY or identity.get(key)) and value != identity.get(key))
                    or (result.get(key) and value != result[key])):
                return {**identity, "dispatch_conflict": True}
            identity[key] = value
    for key, value in remote.items():
        if identity.get(key) and identity[key] != value:
            return {**identity, "dispatch_conflict": True}
        identity[key] = value
    return identity


def execution_rows(log: dict[str, Any]) -> list[dict[str, Any]]:
    # A summary is usable only when it preserves the original event, not
    # when it merely enumerates the distinct values in each column.
    events = log.get("events")
    if not isinstance(events, list) or not events:
        detail = log.get("execute_identity_detail")
        matched = detail.get("matched_event") if isinstance(detail, dict) else None
        events = [matched or log.get("last_execute_context")]
    return [{key: event[key] for key in PROOF_FIELDS if key in event}
            for event in events if isinstance(event, dict)
            and event.get("path") == "/execute" and event.get("audit_kind") == "execute_payload"
            and event.get("auth_ok") is True]


def match_execution(events: list[dict[str, Any]], expected: dict[str, Any]) -> dict[str, Any] | None:
    if expected.get("dispatch_conflict") or not all(str(expected.get(key) or "").strip() for key in IDENTITY):
        return None
    return next((event for event in reversed(execution_rows({"events": events}))
                 if all(event.get(key) == value for key, value in expected.items())), None)
