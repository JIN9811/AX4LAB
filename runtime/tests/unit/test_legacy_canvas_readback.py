"""Read prior v1 review receipts after the authoring path switches to handoff edits."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from agents.core.orchestrator.canvas_connections import canvas_delta, canvas_packet, missing_sources
from agents.core.orchestrator.operator_revision import compose_canvas
from app.operator_canvas import canvas_display
from orchestrator.approval_binding import fingerprint
from tests.unit.test_canvas_connections import response
from tests.unit.test_operator_revision import example, revise


def archived_review(status):
    inputs, previous = example()
    inputs["capabilities"]["fit"]["predicates"] = ["quality:inspect"]
    primary, original, _ = revise(
        [{"op": "itinerary", "steps": [0, 2, 1, 3, 4]}], inputs=inputs, previous=previous
    )
    sources = missing_sources(primary.candidate)
    packet = canvas_packet(original, primary, sources)
    assert packet["repair_format"] == "canvas_connections.v1"
    program = primary.candidate.graph_edit.model_dump(exclude_none=True)
    itinerary = [s.model_dump(exclude_none=True) for s in primary.candidate.steps]
    digest = fingerprint(primary.candidate.model_dump(exclude_none=True))
    trace = {
        "format": "canvas_connections.v1", "status": status, "sources": sources,
        "primary_digest": digest, "primary_program_digest": fingerprint(program),
        "itinerary_digest": fingerprint(itinerary), "initial_response_sha256": primary.provider_text_sha256,
        "initial_packet_digest": primary.packet_digest, "initial_delivery": primary.receipt,
        "packet": packet, "packet_digest": fingerprint(packet),
    }
    if status == "applied":
        raw = response()
        text = json.dumps(raw)
        delta = canvas_delta(packet, raw)
        integrated, _, _ = compose_canvas(previous, primary, delta["changes"], inputs)
        program = integrated.graph_edit.model_dump(exclude_none=True)
        digest = fingerprint(integrated.model_dump(exclude_none=True))
        trace.update(provider_text=text, provider_text_sha256=sha256(text.encode()).hexdigest(),
                     provider_json_digest=fingerprint(raw), delivery={**primary.receipt, "response_id": "saved-v1"},
                     operations=delta["changes"], goals=delta["goals"], final_program_digest=fingerprint(program))
    else:
        trace["reason"] = "The previous planning turn ended before receipt."
    edit = {
        "canvas_completion": trace, "provider_text": primary.provider_text,
        "provider_text_sha256": primary.provider_text_sha256, "provider_json_digest": primary.provider_json_digest,
        "packet_digest": primary.packet_digest, "parent_digest": primary.parent_digest, "delivery": primary.receipt,
    }
    record = {"program": program, "operator_request": primary.request, "proposed_itinerary": itinerary,
              "response_digest": digest, "operator_edit": edit}
    return {"inverse_design": record}


@pytest.mark.parametrize("status", ["applied", "held"])
def test_reads_exact_legacy_canvas_without_changing_stored_evidence(status):
    draft = archived_review(status)
    snapshot = deepcopy(draft)
    edit = draft["inverse_design"]["operator_edit"]
    trace = edit["canvas_completion"]
    public = canvas_display(draft, edit)
    assert public["status"] == status and public["sources"] == ["start", "fit", "capture"]
    assert public["primary_digest"] == trace["primary_digest"]
    assert "provider_text" not in public and "packet" not in public
    if status == "applied":
        assert public["operations"] == [{"op": "outbound", "source": source} for source in trace["sources"]]
        assert public["goals"] == trace["goals"] and public["response_sha256"] == trace["provider_text_sha256"]
    else:
        assert public["reason"] == trace["reason"] and "operations" not in public
    assert draft == snapshot


@pytest.mark.parametrize("wrong", ["unknown_format", "packet_format", "receipt_bytes", "program"])
def test_legacy_readback_rejects_relabelled_or_tampered_receipt(wrong):
    draft = archived_review("applied")
    record = draft["inverse_design"]
    edit = record["operator_edit"]
    trace = edit["canvas_completion"]
    if wrong == "unknown_format":
        trace["format"] = "canvas_connections.v99"
    elif wrong == "packet_format":
        trace["packet"]["repair_format"] = "canvas_handoffs.v2"
        trace["packet_digest"] = fingerprint(trace["packet"])
    elif wrong == "receipt_bytes":
        trace["provider_text"] += " "
    else:
        record["program"]["actions"][-1]["reason"] = "Another plan"
    with pytest.raises(ValueError):
        canvas_display(draft, edit)
