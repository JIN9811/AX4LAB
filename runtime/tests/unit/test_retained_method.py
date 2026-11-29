from copy import deepcopy
import json

import pytest

from agents.core.orchestrator.feedback_resolution import clarification_schema, clarification_view, validate_clarification_reply
from agents.core.orchestrator.review_method import retained_context
from tests.unit.test_feedback_resolution import bound, experiment


def test_scoped_method_and_actual_prior_answers_do_not_supply_answers_to_the_agent():
    fresh, before, authored = experiment()
    packet = bound(fresh, before, authored)
    parent_hash = packet["base"]["parent_digest"]
    parent = {"digest":parent_hash,"revision":3,"inverse_design":{"response_digest":packet["base"]["effective_digest"]},
              "protocol":{"question":"Which sample is brightest?","factors":["angle"],"replicates":2,
                          "endpoints":[{"metric":"brightness","unit":"cd","stage":"spectrum","evidence_status":"planned"}]},
              "planning_brief":{"clarifications":[{"answer":"Measure twice."}]}}
    pending = {"parent_digest":parent_hash, "requested_change":"same review",
               "prior_answers":[{"requested_change":"same review","answer":"Pause on a detector error."}]}
    packet["retained_context"] = retained_context(parent,pending,packet,original_request="Use the same detector.",
                                                  boundary_request="Review once.")
    view = clarification_view(packet,question="Which metric?")
    assert view["view"] == "clarification_answer.v2" and view["retained_context"]["protocol"]["replicates"] == 2
    assert [v["text"] for v in view["retained_context"]["operator_answers"]] == [
        "Measure twice.","Use the same detector.","Review once.","Pause on a detector error."]
    assert json.loads(json.dumps(view,sort_keys=True)) == clarification_view(json.loads(json.dumps(packet,sort_keys=True)),question="Which metric?")
    form = clarification_schema(packet)["anyOf"][-1]
    assert form["properties"]["decision"]["enum"] == view["decision_scope"]
    for decision in ("metric","experiment.setup",None):
        with pytest.raises(ValueError):
            validate_clarification_reply({"kind":"clarify","question":"Which metric?","decision":decision},packet=packet)
    raw = {"kind":"clarify","question":"Should detector faults wait for review?","decision":"boundary"}
    assert validate_clarification_reply(raw,packet=packet) == {"kind":"clarify","question":raw["question"]}
    assert raw["decision"] == "boundary"
    wrong = deepcopy(parent)
    wrong["digest"]="another"
    with pytest.raises(ValueError):
        retained_context(wrong,pending,packet,original_request="one",boundary_request="two")
    wrong=deepcopy(parent)
    wrong["protocol"]["endpoints"][0].update(binding="registered_study_measurement",study_id="foreign")
    with pytest.raises(ValueError):
        retained_context(wrong,pending,packet,original_request="one",boundary_request="two")
