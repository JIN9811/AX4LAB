from copy import deepcopy

import pytest

from agents.core.orchestrator.feedback_segments import segment_delta, segment_packet, segment_schema
from agents.core.orchestrator.feedback_replan import feedback_packet
from orchestrator.approval_binding import fingerprint
from tests.unit.test_feedback_replan import answer, source, phased_source


def packet(base=None):
    base = base or feedback_packet(source())
    bad = answer()
    bad["cycle"]["visits"][-1] = 20
    return segment_packet(base, rejected={
        "packet_digest": fingerprint(base), "document": bad, "provider_text_sha256": "c"*64,
        "delivery": {"response_id":"recorded-in-unit", "provider":"fixture", "endpoint":"private"},
        "findings": [{"code":"bad_cycle", "detail":"Last index is outside the declared walk."}],
    })


def correction():
    return {"kind":"revise", "seed":[], "trial":["design","spectrum"],
            "after_result":["score","log","rank","review"], "observation":"spectral_score.v1",
            "consumer":"rank", "evidence":[0,1], "reason":"Measure first and rank the recorded spectrum",
            "sources":{"review":{"order":["decision:hold","decision:finish","decision:repeat"],
                                 "fallback":"decision:hold", "evidence":[2], "reason":"Await explicit review"}}}


def test_named_operations_reuse_one_trial_and_signed_provider_derivation():
    base = feedback_packet(source())
    saved = deepcopy(base)
    p = packet(base)
    assert base == saved and p["rejected"]["packet_digest"] == fingerprint(base)
    assert "endpoint" not in p["rejected"]["delivery"]
    assert p["rejected"]["proposal"]["continuation"][-1] == {"missing_visit":20}
    d = correction()
    snapshot = deepcopy(d)
    out = segment_delta(p, d)
    assert d == snapshot
    assert out["cycle"]["stages"] == ["score","log","rank","review","design","spectrum","score"]
    assert set(v["source"] for v in out["changes"] if v["op"]=="outbound") == {"start","log","review"}
    assert out["cycle"]["observation"] == "spectral_score.v1" and out["cycle"]["consumer"] == 5
    assert segment_delta(p, {"kind":"clarify","question":"Which optical standard is valid?"})["changes"] == []
    assert p["base"] == base["base"] and p["answer_to"] == base["answer_to"]


@pytest.mark.parametrize("variant", ["old_consumer","wrong_port","unknown_owner","fallback","duplicate","stale",
                                    "protected_drop","unrelated_quote","unscoped_finding","numeric_walk"])
def test_named_semantic_repair_holds_unjustified_choices(variant):
    p, raw = packet(), correction()
    if variant == "old_consumer":
        raw["seed"] = ["rank"]
    if variant == "wrong_port":
        raw["observation"] = "derived_optical_guess"
    if variant == "unknown_owner":
        raw["consumer"] = "oracle"
    if variant == "fallback":
        raw["sources"]["review"]["fallback"] = "decision:repeat"
    if variant == "duplicate":
        raw["sources"]["review"]["order"].append("decision:repeat")
    if variant == "stale":
        p["format"] = "unknown"
    if variant == "protected_drop":
        raw["sources"]["review"].update(order=["decision:repeat","decision:finish"],drop=["decision:hold"])
    if variant == "unrelated_quote":
        raw["evidence"] = [22]
    if variant == "unscoped_finding":
        p["required_sources"] = ["review"]
        raw["sources"] = {}
    if variant == "numeric_walk":
        raw["trial"] = [3,4]
    with pytest.raises(ValueError):
        segment_delta(p,raw)


def test_diagnosed_multiple_signal_owner_requires_authored_winning_and_recheck_policy():
    p1, _ = phased_source()
    p1["findings"] = [{"code":"phase_signals_missing","source":"spectrum","witness":{"signal_inputs":{}}},
                      {"code":"guard_decision_missing","source":"review","witness":{"signal_inputs":{}}}]
    p = packet(p1)
    assert set(p["required_sources"]) == {"spectrum","review"}
    assert set(segment_schema(p)["anyOf"][0]["properties"]["sources"]["required"]) == {"spectrum","review"}
    d = correction()
    d["after_result"].insert(1, {"stage":"spectrum","purpose":"Record the fresh background","operation":"blank"})
    d["sources"]["spectrum"] = {"order":["focus:unsafe","next_stage:spectrum","next_stage:log","focus:usable"],
                                "phase":"next_stage:log","fallback":"focus:unsafe","evidence":[2],"reason":"Hold or recheck"}
    out = segment_delta(p,d)
    assert out["handoffs"][0]["target"] == "log"
    for case in ("missing","priority","pending","absent","unsupported"):
        bad = deepcopy(d)
        tab = bad["sources"]["spectrum"]
        if case == "missing": del bad["sources"]["spectrum"]
        if case == "priority": tab["order"][0],tab["order"][2] = tab["order"][2],tab["order"][0]
        if case == "pending": tab["order"].remove("next_stage:spectrum")
        if case == "absent": tab["fallback"] = "focus:usable"
        if case == "unsupported": tab["order"].append("imagined:signal")
        with pytest.raises(ValueError):
            segment_delta(p,bad)


def test_mismatched_parent_rejection_and_duplicate_stage_purpose_do_not_select_by_guesswork():
    p = feedback_packet(source())
    with pytest.raises(ValueError):
        segment_packet(p,rejected={"packet_digest":"0"*64, "document":answer()})
    d = correction()
    d["trial"].insert(0,"spectrum")
    with pytest.raises(ValueError):
        segment_delta(packet(),d)


def test_unmentioned_rows_keep_their_relative_order_and_explicit_seed_phase_is_required():
    p = packet()
    d = correction()
    d["sources"]["review"]["order"] = ["decision:hold"]
    out = segment_delta(p,d)
    table = next(item["routes"] for item in out["changes"] if item.get("source")=="review")
    assert [row["when"] for row in table] == ["decision:hold","decision:repeat","decision:finish"]

    s = source()
    s["owners"]["rank"].update(operations=["sample_grid","rank_score"],phase_contracts={
        "sample":{"operation":"sample_grid","requires":["domain"],"produces":["proposal"]},
        "rank":{"operation":"rank_score","requires":["spectral_value"],"produces":["proposal"]}})
    p = packet(feedback_packet(s))
    assert p["seed_phase_operations"]["rank"] == {"sample_grid":["domain"],"rank_score":["spectral_value"]}
    d["seed"] = ["rank"]
    with pytest.raises(ValueError,match="explicit registered phase"):
        segment_delta(p,d)
    d["seed"] = [{"stage":"rank","operation":"rank_score","purpose":"Guess past values"}]
    with pytest.raises(ValueError,match="before the first"):
        segment_delta(p,d)
