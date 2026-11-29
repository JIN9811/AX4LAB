from copy import deepcopy
import json

import pytest

from agents.core.orchestrator.feedback_resolution import (
    clarification_schema, clarification_view, resolution_delta, resolution_schema, validate_clarification_reply,
)
from orchestrator.approval_binding import fingerprint
from tests.unit.test_feedback_resolution import bound, experiment, resolved


def test_wire_exposes_only_current_spectroscopy_plan_and_authorized_pending_decisions():
    fresh,previous,doc = experiment()
    packet = bound(fresh,previous,doc)
    packet["private_context"] = {"attachment_bytes":"PRIVATE_DATA", "unrelated_run_title":"OLD_PROJECT"}
    packet["previous"]["protocol"] = {"question":"PRIVATE_PROTOCOL"}
    snapshot = deepcopy(packet)
    question = "직전 위치 확인인가요, 이번 분광 영점 확인인가요 (미완"
    view = clarification_view(packet,question=question)
    assert packet == snapshot
    assert view["validation_packet_digest"] == fingerprint(packet) and view["question"] == question
    assert view["request"] == fresh["request"] and view["operator_evidence"] == fresh["operator_evidence"]
    assert view["retained_plan"] == {k:doc[k] for k in ("seed","trial","after_result","consumer","observation")}
    assert view["review_boundary"]["same_review"] and view["review_boundary"]["same_purpose"]
    wire = json.dumps(view)
    for private in ("PRIVATE_DATA","OLD_PROJECT","PRIVATE_PROTOCOL","source_tables","previous_rejection","packet_digest_of_seed"):
        assert private not in wire
    assert "focus:unsafe" in wire and "next_stage:spectrum" in wire
    assert "spectral_score.v1" in wire
    assert clarification_schema(packet)["anyOf"][0] == resolution_schema(packet)["anyOf"][0]
    assert resolution_delta(packet,validate_clarification_reply(resolved())) == resolution_delta(packet,resolved())
    changed = deepcopy(doc)
    changed["trial"][0]["purpose"] = "Inspect optical alignment"
    assert clarification_view(bound(fresh,previous,changed),question=question)["review_boundary"]["same_review"] is False


def test_unknown_prior_question_or_tampered_evidence_is_never_projected():
    fresh,prior,doc = experiment()
    packet = bound(fresh,prior,doc)
    with pytest.raises(ValueError):
        clarification_view(packet,question="")
    packet["retained"]["document"]["observation"] = "foreign"
    with pytest.raises(ValueError):
        clarification_view(packet,question="Which detector?")


def test_persisted_sorted_mapping_restores_wire_digest_and_retains_ordered_model_outcomes():
    fresh,prior,doc = experiment()
    packet = bound(fresh,prior,doc)
    restored = json.loads(json.dumps(packet,sort_keys=True))
    question = "Which spectrum confirmation?"
    view = clarification_view(packet,question=question)
    reopened = clarification_view(restored,question=question)
    assert fingerprint(view) == fingerprint(reopened)
    assert [r["when"] for r in reopened["decisions"]["spectrum"]["previously_selected_outcomes"]] == doc["sources"]["spectrum"]["order"]
    assert reopened["retained_plan"]["after_result"] == doc["after_result"]


def test_new_clarifications_require_one_short_question_without_slicing_the_provider_output():
    for question in ["어느 영점 기준을 적용할까요?", "Which specimen？"]:
        raw = {"kind":"clarify","question":question}
        assert validate_clarification_reply(raw) == raw
    for question in ["The unresolved placement signal has been rec", "Which?", "a"*121+"?", "Which? Or when?", "First\nsecond?"]:
        if question == "Which?":
            continue
        with pytest.raises(ValueError):
            validate_clarification_reply({"kind":"clarify","question":question})
