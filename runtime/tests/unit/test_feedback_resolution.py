from copy import deepcopy
import json

import pytest

from agents.core.orchestrator.feedback_replan import feedback_packet
from agents.core.orchestrator.feedback_resolution import resolution_delta, resolution_packet, resolution_schema
from agents.core.orchestrator.indexed_repair import operator_spans
from orchestrator.approval_binding import fingerprint
from tests.unit.test_feedback_replan import phased_source
from tests.unit.test_feedback_segments import correction, packet


def experiment():
    prior, _ = phased_source()
    old_packet = packet(prior)
    draft = correction()
    review = {"stage":"review","purpose":"Review the next optical scan"}
    draft["trial"].insert(0,review)
    draft["after_result"][-1] = deepcopy(review)
    draft["after_result"].insert(1,{"stage":"spectrum","operation":"blank","purpose":"Acquire the blank"})
    draft["sources"]["spectrum"] = {
        "order":["focus:usable","next_stage:log"],"phase":"next_stage:log","fallback":"focus:usable",
        "evidence":[2],"reason":"Prior robot-free optical decision"}
    fresh = deepcopy(prior)
    fresh["request"] = "Share the identical scan review. Use the current blank and hold when it is absent."
    fresh["base"]["request_digest"] = fingerprint(fresh["request"])
    fresh["operator_evidence"] = operator_spans(fresh["request"])
    return fresh,old_packet,draft


def bound(fresh,old,draft):
    return resolution_packet(fresh,previous_request=old["request"],previous_packet=old,
                             previous_response=json.dumps(draft),previous_delivery={"response_id":"recorded-unit"})


def resolved():
    return {"kind":"revise","boundary":"shared_review_once","evidence":[0],"reason":"Share the identical review",
            "phase_decisions":{"spectrum":{"priority":"next_stage","protect":["focus:unsafe"],
                                         "phase":"next_stage:log","waiting":"next_stage:spectrum",
                                         "on_missing":"quarantine","evidence":[1],"reason":"Prefer current blank evidence"}}}


def test_distinct_operator_turn_resolves_the_review_boundary_and_actual_pending_and_failed_signals():
    fresh,older,doc = experiment()
    p = bound(fresh,older,doc)
    before = deepcopy(p)
    out = resolution_delta(p,resolved())
    assert p == before and p["base"] == fresh["base"] and p["retained"]["document"] == doc
    assert out["cycle"]["stages"] == ["score","spectrum","log","rank","review","design","spectrum","score"]
    assert out["handoffs"][0]["when"] == "next_stage:log"
    steps = out["changes"][0]["steps"]
    assert sum(isinstance(step,dict) and step["stage"]=="review" for step in steps) == 2
    rows = next(c["routes"] for c in out["changes"] if c.get("source")=="spectrum")
    assert [r["when"] for r in rows] == ["focus:unsafe","next_stage:spectrum","next_stage:log","focus:usable"]
    assert [r["target"] for r in rows if r["default_route"]] == ["quarantine"]
    rules = resolution_schema(p)["anyOf"][0]["properties"]["phase_decisions"]
    assert rules["required"] == ["spectrum"]
    fields = rules["properties"]["spectrum"]["properties"]
    assert fields["phase"]["enum"] == ["next_stage:log"] and fields["waiting"]["enum"] == ["next_stage:spectrum"]
    assert fields["protect"]["minItems"] == fields["protect"]["maxItems"] == 1
    assert not resolution_delta(p,{"kind":"clarify","question":"Which scanner receipt is current?"})["changes"]


@pytest.mark.parametrize("variant", ["separate","unlike_review","wrong_priority","wrong_wait","wrong_phase","unsafe_missing",
                                    "lost_protection","new_stages","uncited","foreign_review","repeated_request","tamper"])
def test_specific_operator_decisions_cannot_suppress_prior_guards_or_forge_a_new_campaign(variant):
    fresh,old,doc = experiment()
    d = resolved()
    v = d["phase_decisions"]["spectrum"]
    if variant == "separate": d["boundary"]="separate"
    if variant == "unlike_review": doc["trial"][0]["purpose"]="Review calibration overshoot"
    if variant == "wrong_priority": v["priority"]="focus"
    if variant == "wrong_wait": v["waiting"]="focus:usable"
    if variant == "wrong_phase": v["phase"]="focus:usable"
    if variant == "unsafe_missing": v["on_missing"]="design"
    if variant == "lost_protection": v["protect"]=[]
    if variant == "new_stages": d["seed"]=["rank"]
    if variant == "uncited": v["evidence"]=[19]
    if variant == "foreign_review": old["base"]["parent_digest"]="c"*64
    if variant == "repeated_request": fresh.update(request=old["request"])
    with pytest.raises(ValueError):
        p = bound(fresh,old,doc)
        if variant == "tamper": p["retained"]["document"]["consumer"]="design"
        resolution_delta(p,d)
