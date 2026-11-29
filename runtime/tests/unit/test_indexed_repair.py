from copy import deepcopy

import pytest

from agents.core.orchestrator.indexed_repair import (
    indexed_repair_schema, normalize_indexed_repair, operator_spans, validate_indexed_goals,
)


ANSWER = "📐 3.5 mm에서 확인. 반복. 반복. 배치 불확실 시 보류."
PACKET = {"request": ANSWER, "roles": {"entry": "start", "guard": "review", "success": "finish", "failure": "stop"},
          "owners": {"optics": {"predicates": ["lost", "signal"]}, "load": {"predicates": ["peak"]}},
          "previous": {"steps": [{"stage": "start", "purpose": "open"}, {"stage": "optics", "purpose": "scan"}]}}


def sample():
    return {"kind": "revise", "groups": [
        {"evidence": [1], "reason": "반복 측정", "changes": [{"op": "protocol", "field": "replicates", "value": 3}]}],
        "itinerary": {"evidence": [1, 2], "reason": "목적별 검토", "steps": [0, {"stage": "load", "purpose": "측정"}]},
        "outbound": {"optics": {"evidence": [2, 3], "reason": "광학 신호 판정", "routes": [
            {"target": "stop", "when": "lost", "default_route": False, "reason": "신호 유실"}]}}}


def test_exact_nonoverlapping_unicode_spans_cover_every_nonspace_character():
    given = "  " + ANSWER + "\n\t" + "측" * 175
    rows = operator_spans(given)
    assert [r["id"] for r in rows] == list(range(len(rows)))
    assert [r["quote"] for r in rows[:4]] == ["📐 3.5 mm에서 확인.", "반복.", "반복.", "배치 불확실 시 보류."]
    assert len({r["start"] for r in rows}) == len(rows)
    assert all(r["quote"] == given[r["start"]:r["end"]] and len(r["quote"]) <= 160 for r in rows)
    assert "".join("".join(r["quote"].split()) for r in rows) == "".join(given.split())
    many = "x. " * 100
    assert len(operator_spans(many)) <= 24
    assert "".join("".join(r["quote"].split()) for r in operator_spans(many)) == "".join(many.split())
    padded = "α" + " " * 330 + "β"
    assert [(a["quote"],a["start"]) for a in operator_spans(padded)] == [("α",0),("β",331)]
    for invalid in (None, "", "   ", "x" * 3841):
        with pytest.raises(ValueError):
            operator_spans(invalid)


def test_dedicated_walk_and_duplicate_wording_resolve_to_distinct_scoped_spans():
    raw = sample()
    original = deepcopy(raw)
    doc = normalize_indexed_repair(raw, original_packet=PACKET)
    assert raw == original and [e["op"] for e in doc["changes"]] == ["protocol", "itinerary", "outbound"]
    assert doc["changes"][1]["steps"] == raw["itinerary"]["steps"]
    assert doc["changes"][2]["routes"] == raw["outbound"]["optics"]["routes"]
    goals = doc["goals"]
    assert [g["evidence_id"] for g in goals] == [1, 2, 3]
    assert [(g["quote"],g["changes"]) for g in goals] == [("반복.",[0,1]),("반복.",[1,2]),("배치 불확실 시 보류.",[2])]
    assert goals[0]["start"] != goals[1]["start"] and goals[0]["reason"] == "반복 측정\n목적별 검토"
    assert validate_indexed_goals(ANSWER,doc["changes"],goals) == goals
    for bad in ({**goals[0],"start":goals[1]["start"]}, {**goals[0],"end":True}, {**goals[0],"evidence_id":True},
                {**goals[0],"changes":[0,0]}, {**goals[0],"quote":"외부 응답"}, {**goals[0],"changes":[1]}, None):
        with pytest.raises(ValueError):
            validate_indexed_goals(ANSWER,doc["changes"],[bad,*goals[1:]])


def test_provider_schema_has_scoped_integer_ids_a_single_itinerary_and_no_hidden_outbound():
    schema = indexed_repair_schema(PACKET)
    assert list(schema["properties"]) == ["kind","groups","itinerary","outbound","question"]
    assert "itinerary" not in schema["required"] and "outbound" in schema["required"]
    assert set(schema["properties"]["outbound"]["properties"]) == {"start","review","load","optics"}
    assert schema["$defs"]["OperatorEvidenceId"] == {"type":"integer","enum":[0,1,2,3]}
    assert "quote" not in str(schema)
    group = schema["$defs"][schema["properties"]["groups"]["items"]["$ref"].split("/")[-1]]
    assert not any(i.get("$ref","").endswith(("/Outbound","/Itinerary")) for i in group["properties"]["changes"]["items"]["anyOf"])
    assert indexed_repair_schema({**PACKET,"previous":{"reference":"foreign"}}) == schema


@pytest.mark.parametrize("patch", [
    {"itinerary":{"evidence":[],"reason":"x","steps":[0]}},
    {"itinerary":{"evidence":[-1],"reason":"x","steps":[0]}},
    {"itinerary":{"evidence":[True],"reason":"x","steps":[0]}},
    {"itinerary":{"evidence":[2,2],"reason":"x","steps":[0]}},
    {"itinerary":{"evidence":[4],"reason":"x","steps":[0]}},
    {"itinerary":{"evidence":["1"],"reason":"x","steps":[0]}},
    {"groups":[{"evidence":[1],"reason":"x","changes":[{"op":"itinerary","steps":[0]}]}]},
    {"groups":[{"evidence":[1],"reason":"x","changes":[{"op":"outbound","source":"optics","routes":[]}]}]},
    {"groups":[{"evidence":[1],"reason":"x","changes":[{"op":"protocol","field":"replicates","value":"3"}]}]},
    {"outbound":{"load":{"evidence":[1],"reason":"x","routes":[{"target":"finish","when":"lost","default_route":True,"reason":"x"}]}}},
    {"question":"추가 질문?"},
])
def test_ambiguous_or_unregistered_writes_are_rejected(patch):
    with pytest.raises(ValueError):
        normalize_indexed_repair({**sample(),**patch},original_packet=PACKET)


def test_clarification_has_no_edits_or_invented_evidence():
    for itinerary in ({}, {"itinerary":None}):
        doc = {"kind":"clarify","groups":[],"outbound":{},"question":"Which load?",**itinerary}
        assert normalize_indexed_repair(doc,original_packet=PACKET) == {
            "kind":"clarify","changes":[],"goals":[],"question":"Which load?"}
