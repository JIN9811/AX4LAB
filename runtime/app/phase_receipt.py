"""Verify the completed review receipt before reserving a single same-turn corrective author call."""
from hashlib import sha256

from agents.core.orchestrator.feedback_phase import invalid_waits
from agents.core.orchestrator.feedback_resolution import clarification_view, resolution_delta
from agents.core.orchestrator.operator_revision import read_operator_document
from app.feedback_question import _read
from orchestrator.approval_binding import fingerprint


def phase_source(path, packet, question, *, seed_name, seed_digest, question_delivery):
    source = _read(path)
    if source.get("status") != "resolution_answered" or path.is_symlink():
        raise ValueError("A completed local feedback response is required before a phase correction.")
    actor = source.get("delivery", {})
    base = packet["base"]
    if (not actor.get("response_id") or actor["response_id"] == question_delivery.get("response_id")
            or any(actor.get(key) != question_delivery.get(key) for key in ("provider","endpoint","model"))
            or source.get("resolution_source") != seed_name or source.get("marker_digest") != seed_digest
            or source.get("parent_digest") != base["parent_digest"]):
        raise ValueError("The completed phase proposal belongs to another provider or pending design.")
    original = {k:v for k,v in packet.items() if k != "phase_repair"}
    if source.get("phase_family_version") == 1:
        original["phase_family_version"] = 1
    if (fingerprint(original) != source.get("packet_digest")
            or fingerprint(clarification_view(original,question=question)) != source.get("wire_digest")):
        raise ValueError("The original operator request or owner phase contracts changed.")
    text = source["provider_text"]
    if sha256(text.encode()).hexdigest() != source.get("provider_text_sha256"):
        raise ValueError("The original terminal model text cannot be verified.")
    proposal = read_operator_document(text)
    deficits = invalid_waits(original,proposal)
    try:
        resolution_delta(original,proposal)
    except ValueError:
        pass
    else:
        raise ValueError("The recorded response did not require a phase repair.")
    return {"marker":path.name, "marker_digest":fingerprint(source), "packet_digest":source["packet_digest"],
            "provider_text_sha256":source["provider_text_sha256"], "provider_json_digest":fingerprint(proposal),
            "delivery":actor, "run_id":source["run_id"], "session_id":source["session_id"],
            "proposal":proposal, "invalid_choices":deficits}
