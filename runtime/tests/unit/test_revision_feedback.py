from copy import deepcopy

import pytest

from agents.core.orchestrator.revision_feedback import rejection_feedback, repair_packet
from orchestrator.approval_binding import fingerprint


ANSWER = "Use fresh coupons and hold if saturated."
PACKET = {
    "operation": "revise_experiment_graph", "request": ANSWER, "goal_link_version": 1,
    "base": {"parent_digest": "a" * 64}, "previous": {"summary": "Compare wavelengths."},
    "owners": {"detector": {"predicates": ["saturated", "offline"]}},
    "findings": [], "instruction": "Return a flat change list.",
    "answer_to": {"kind": "clarification", "text": "Which data and conditions?"},
}
DELIVERY = {"provider": "vllm", "model": "test", "endpoint": "local-only", "response_id": "test-1"}


def feedback(changes, goals):
    return rejection_feedback(PACKET, {"kind": "revise", "changes": changes, "goals": goals}, ValueError("rejected"))


def test_simultaneous_validator_failures_point_to_original_positions():
    outbound = {"op": "outbound", "source": "detector", "routes": [
        {"target": "qa", "when": "foreign", "default_route": True, "reason": "Hold"},
        {"target": "finish", "default_route": True, "reason": "Finish"},
    ]}
    changes = [outbound, {"op": "protocol", "field": "replicates", "value": "three each"}, outbound]
    goals = [{"quote": "invented", "changes": [0, 0, 9], "reason": "model statement"}]
    findings = feedback(changes, goals)
    tags = {(f["code"], f["path"]) for f in findings}
    assert {("invalid_quote", "/goals/0/quote"), ("repeated_edit_index", "/goals/0/changes/1"),
            ("unknown_edit_index", "/goals/0/changes/2"), ("uncovered_edits", "/changes"),
            ("duplicate_write", "/changes/2"), ("unsupported_predicate", "/changes/0/routes/0/when"),
            ("duplicate_default", "/changes/0/routes/1/default_route"), ("invalid_replicates", "/changes/1/value")} <= tags
    assert "1, 2" in next(f["message"] for f in findings if f["code"] == "uncovered_edits")
    assert "saturated" in next(f["message"] for f in findings if f["code"] == "unsupported_predicate")


@pytest.mark.parametrize("replicates", [1, None, "3 per condition"])
def test_existing_replicate_compatibility_and_multiple_valid_attributions(replicates):
    changes = [{"op": "protocol", "field": "replicates", "value": replicates}]
    goals = [{"quote": q, "changes": [0], "reason": "specified by user"} for q in ["fresh coupons", "hold"]]
    issues = feedback(changes, goals)
    assert [row["code"] for row in issues] == ["invalid_revision"]


def test_quote_uniqueness_and_untrusted_failures_are_bounded():
    packet = {**PACKET, "request": "repeat or repeat"}
    changes = [{"op": "summary", "text": "new"}]
    goals = [{"quote": "repeat", "reason": "which one?", "changes": [0]}]
    result = rejection_feedback(packet, {"kind": "revise", "changes": changes, "goals": goals},
                                ValueError("untrusted secret detail"))
    assert result[0]["code"] == "invalid_quote"
    assert "secret" not in str(result)
    bad = feedback(changes, [{"quote": {"wrong": "type"}, "changes": [False, [], -1]}])
    assert bad and len(bad) <= 32


def test_repairs_preserve_exact_authored_evidence_and_use_grouped_contract():
    doc = {"kind": "revise", "changes": [{"op": "summary", "text": "sample"}], "goals": []}
    issues = feedback(doc["changes"], [])
    prior, draft = deepcopy(PACKET), deepcopy(doc)
    linked = repair_packet(PACKET, document=doc, receipt=DELIVERY, content_sha256="e" * 64, findings=issues)
    assert PACKET == prior and doc == draft
    assert linked["operation"] == "repair_experiment_graph_revision"
    assert all(linked[key] == prior[key] for key in prior if key not in ("operation", "instruction"))
    assert "groups" in linked["instruction"] and linked["instruction"] != prior["instruction"]
    record = linked["repair"]
    assert record["proposed_delta"] == doc and record["findings"] == issues
    assert record["provider_json_digest"] == fingerprint(doc)
    assert record["initial_packet_digest"] == fingerprint(prior) and record["provider_text_sha256"] == "e" * 64
    assert record["delivery_digest"] == fingerprint(DELIVERY)
    assert record["delivery"] == {"provider": "vllm", "model": "test", "response_id": "test-1"}
    assert "local-only" not in str(linked)
    with pytest.raises(ValueError):
        repair_packet(linked, document=doc, receipt=DELIVERY, content_sha256="e" * 64, findings=issues)
    with pytest.raises(ValueError):
        repair_packet(PACKET, document={**doc, "body": "x"*25000}, receipt=DELIVERY,
                      content_sha256="e" * 64, findings=issues)
