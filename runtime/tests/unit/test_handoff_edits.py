from copy import deepcopy

import pytest

from agents.core.orchestrator.canvas_connections import missing_sources
from agents.core.orchestrator.handoff_edits import handoff_delta, handoff_packet, handoff_schema
from tests.unit.test_operator_revision import example, revise


def optical_case():
    inputs, old = example()
    document = old.model_dump()
    # The spectrometer's frame status and calibrated handoff may coexist.
    pool = inputs["capabilities"]["capture"]["predicates"] = [
        "next_stage:fit", "next_stage:abort", "utm_clear_next_stage:capture", "utm_clear_next_stage:fit",
        "utm_clear_next_stage:check", "quality:check"]
    rows = document["graph_edit"]["actions"]
    old_capture = next(x for x in rows if x.get("source") == "capture")
    old_capture.update(when=pool[0],default_route=True)
    rows.extend([{"op":"connect","source":"capture","target":destination,"when":signal,
                  "default_route":False,"reason":"Preserve reference handoff"}
                 for destination,signal in (("abort",pool[1]),("capture",pool[2]))])
    previous = type(old).model_validate(document)
    result, original, _ = revise([{"op":"itinerary","steps":[0,2,1,3,4]}],inputs=inputs,previous=previous)
    return handoff_packet(original,result,missing_sources(result.candidate))


def authored(option, why="Use the calibrated state"):
    return {**option, "evidence":[0], "reason":why}


def test_owner_options_are_bound_to_precise_visit_and_actual_target():
    p = optical_case()
    assert p["repair_format"] == "canvas_handoffs.v2"
    assert [(k,r["source_visit"],r["target_visit"],r["source"],r["target"]) for k,r in p["handoffs"].items()] == [
        ("visit_0",0,1,"start","fit"),("visit_1",1,2,"fit","capture"),("visit_2",2,3,"capture","check")]
    c = p["handoffs"]["visit_2"]["choices"]
    assert {r["when"] for r in c if "when" in r} == {"utm_clear_next_stage:check"}
    assert not p["handoffs"]["visit_1"]["choices"]  # Guard fallback, no published target signal.
    assert len(handoff_schema(p)["anyOf"]) == 1
    clarify = {"kind":"clarify","visit":"visit_1","missing":"observation",
               "question":"Which authenticated calibration observation is available?"}
    assert handoff_delta(p,clarify)["changes"] == []
    with pytest.raises(ValueError):
        handoff_delta(p,{"kind":"clarify","question":"Should I connect these stages?"})
    altered = deepcopy(p)
    altered["handoffs"]["visit_1"]["choices"] = [{"action":"replace_default","old_target":"check"}]
    with pytest.raises(ValueError):
        handoff_delta(altered,clarify)


def fork_case():
    inputs, old = example()
    # Reuse the real reviewed source but use an independent spectrum processing objective.
    inputs["capabilities"]["fit"]["predicates"] = ["next_stage:capture"]
    inputs["capabilities"]["capture"]["predicates"] = ["next_stage:fit","next_stage:abort",
                                                       "utm_clear_next_stage:capture","utm_clear_next_stage:check"]
    d = old.model_dump()
    r = next(row for row in d["graph_edit"]["actions"] if row.get("source") == "capture")
    r.update(when="next_stage:fit",default_route=True)
    for target, signal in [("abort","next_stage:abort"),("capture","utm_clear_next_stage:capture")]:
        d["graph_edit"]["actions"].append({"op":"connect","source":"capture","target":target,"when":signal,
                                          "default_route":False,"reason":"Owner outcome"})
    plan = type(old).model_validate(d)
    result, packet, _ = revise([{"op":"itinerary","steps":[0,2,1,3,4]}],inputs=inputs,previous=plan)
    return handoff_packet(packet,result,missing_sources(result.candidate))


def raw():
    return {"kind":"revise","handoffs":{
        "visit_0":authored({"action":"replace_default","old_target":"capture"}),
        "visit_1":authored({"action":"insert_condition","when":"next_stage:capture","priority":0}),
        "visit_2":authored({"action":"prioritize_protected_then_insert","when":"utm_clear_next_stage:check",
                            "old_when":"utm_clear_next_stage:capture","hold_on_missing":True})}}


def test_explicit_priority_fallback_and_old_signal_replacement_with_independent_optical_targets():
    p = fork_case()
    state = deepcopy(p)
    changes = handoff_delta(p, raw())
    assert p == state
    tables = {edit["source"]:edit["routes"] for edit in changes["changes"]}
    assert [(r["target"],r["default_route"]) for r in tables["capture"]] == [("abort",True),("check",False),("fit",False)]
    def destination(**signals):
        for row in tables["capture"]:
            key, value = row["when"].split(":")
            if signals.get(key) == value:
                return row["target"]
        return next(row["target"] for row in tables["capture"] if row["default_route"])
    assert destination(next_stage="abort",utm_clear_next_stage="check") == "abort"
    assert destination(next_stage="fit",utm_clear_next_stage="check") == "check"
    assert destination(next_stage="fit") == "fit"
    assert destination() == "abort"
    assert len(changes["goals"]) == 1 and changes["goals"][0]["changes"] == [0,1,2]
    assert changes["handoffs"][2]["reason"] == raw()["handoffs"]["visit_2"]["reason"]


@pytest.mark.parametrize("field,value",[("when","utm_clear_next_stage:fit"),("old_when","next_stage:abort"),
    ("hold_on_missing",1),("evidence",[123]),("action","ignored")])
def test_tampered_edits_never_become_completed_outbound_tables(field,value):
    d = raw()
    d["handoffs"]["visit_2"][field] = value
    with pytest.raises(ValueError):
        handoff_delta(fork_case(),d)
