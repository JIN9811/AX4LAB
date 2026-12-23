"""Keep the unaccepted model edits out of the conversation and the next planning request."""
from hashlib import sha256
import json
import re

from orchestrator.approval_binding import fingerprint
from orchestrator.experimental_setup import atomic_write_json


def _path(controller, digest):
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid pending question receipt.")
    return controller._planning_transcript_path().parent / "operator_review_receipts" / (digest + ".json")


def _reference(record, digest):
    return {"disposition": "question_only", "receipt_digest": digest,
            "provider_text_sha256": record["provider_text_sha256"], "response_id": record["delivery"]["response_id"]}


def save_receipt(controller, evidence):
    record = {**evidence, "run_id": controller._state.run_id, "session_id": controller._planning_session_id}
    digest = fingerprint(record)
    path = _path(controller, digest)
    if path.exists():
        if fingerprint(json.loads(path.read_bytes())) != digest:
            raise ValueError("The existing question receipt changed.")
    else:
        atomic_write_json(path, record)
    return _reference(record, digest)


def verify_pending_question(controller, pending, parent):
    ref = pending["question_evidence"]
    digest = ref["receipt_digest"]
    path = _path(controller, digest)
    # A provider document is capped at 24,000 characters; the receipt contains two such documents.
    try:
        with path.open("rb") as handle:
            raw = handle.read(512 * 1024 + 1)
    except OSError:
        raise ValueError("The pending question receipt is unavailable. Reopen the current review.") from None
    if len(raw) > 512 * 1024:
        raise ValueError("The pending question receipt exceeds its size limit.")
    record = json.loads(raw)
    history = pending.get("prior_answers") or []
    requested = history[-1]["answer"] if history else pending["requested_change"]
    if (fingerprint(record) != digest or record["disposition"] != "question_only"
            or _reference(record, digest) != ref or record["run_id"] != controller._state.run_id
            or record["session_id"] != controller._planning_session_id or record["parent_digest"] != parent["digest"]
            or record["request"] != requested or record["question"] != pending["question"]
            or sha256(record["provider_text"].encode()).hexdigest() != ref["provider_text_sha256"]):
        raise ValueError("The question no longer belongs to this exact review.")
