from copy import deepcopy

import pytest

from agents.core.orchestrator.source_repair import normalize_source_repair, source_repair_schema


PACKET = {
    "request": "Hold for temperature. Also record the blank.",
    "roles": {"entry": "start@2", "guard": "review", "success": "done", "failure": "abort"},
    "owners": {"bath": {"predicates": ["warm", "stable"]}, "lamp": {"predicates": ["lit"]}},
}
QUOTE = "Hold for temperature"
SUMMARY = {"op": "summary", "text": "Allow equilibration before review."}


def block(*routes, quote=QUOTE, reason="Wait for stability"):
    return {"quote": quote, "reason": reason, "routes": list(routes)}


def edge(target, when=None):
    return {"target": target, "when": when, "default_route": False, "reason": "Measured condition"}


def correction():
    return {"kind": "revise", "groups": [{"quote": QUOTE, "reason": "Wait for stability", "changes": [SUMMARY]}],
            "outbound": {"lamp": block(edge("review", "lit"), reason="Check the lamp first"),
                         "bath": block(edge("done", "stable"))}}


def deref(schema, value):
    while "$ref" in value:
        value = schema["$defs"][value["$ref"].rsplit("/", 1)[1]]
    return value


def test_source_object_constrains_registered_names_and_local_predicates_without_a_solution_graph():
    schema = source_repair_schema(PACKET)
    assert list(schema["properties"]) == ["kind", "groups", "outbound", "question"]
    by_source = schema["properties"]["outbound"]
    assert by_source["additionalProperties"] is False and not by_source.get("required")
    assert set(by_source["properties"]) == {"bath", "lamp", "start@2", "review"}
    def operands(name):
        group = deref(schema, by_source["properties"][name])
        routes = deref(schema, group["properties"]["routes"])
        branch = deref(schema, routes["items"])
        return {k: deref(schema, v) for k, v in branch["properties"].items()}
    assert set(operands("bath")["target"]["enum"]) == {"bath", "lamp", "review", "done", "abort"}
    assert operands("bath")["when"]["anyOf"][0]["enum"] == ["stable", "warm"]
    assert operands("lamp")["when"]["anyOf"][0]["enum"] == ["lit"]
    assert operands("start@2")["when"]["type"] == "null"
    groups = deref(schema, schema["properties"]["groups"]["items"])
    assert all(item.get("$ref", "").rsplit("/", 1)[-1] != "Outbound"
               for item in groups["properties"]["changes"]["items"]["anyOf"])
    assert source_repair_schema({**PACKET, "previous": {"reference_route": ["invented-stage"]}}) == schema


def test_normalization_preserves_raw_source_order_branch_inputs_and_exact_reasons_once():
    canonical = correction()
    canonical["outbound"]["bath"]["routes"].append({"target": "abort", "reason": "operator abort", "default_route": True})
    original = deepcopy(canonical)
    result = normalize_source_repair(canonical, original_packet=PACKET)
    assert canonical == original
    assert result == {"kind": "revise", "changes": [
        SUMMARY, {"op": "outbound", "source": "lamp", "routes": original["outbound"]["lamp"]["routes"]},
        {"op": "outbound", "source": "bath", "routes": original["outbound"]["bath"]["routes"]},
    ], "goals": [{"quote": QUOTE, "reason": "Wait for stability\nCheck the lamp first", "changes": [0, 1, 2]}]}
    assert normalize_source_repair(canonical) == result


@pytest.mark.parametrize("raw", [
    {"kind": "revise", "groups": [], "outbound": {"absent": block()}},
    {"kind": "revise", "groups": [], "outbound": {"done": block()}},
    {"kind": "revise", "groups": [], "outbound": {"bath": block(edge("start@2"))}},
    {"kind": "revise", "groups": [], "outbound": {"bath": block(edge("lamp", "lit"))}},
    {"kind": "revise", "groups": [], "outbound": {"bath": block(edge("imagined"))}},
    {"kind": "revise", "groups": [], "outbound": {"bath": block(edge("done", "stable"), edge("done", "stable"))}},
    {"kind": "revise", "groups": [], "outbound": {"bath": block(*[{**edge(x), "default_route": True} for x in ("done","abort")])}},
    {"kind": "revise", "groups": [{"quote": QUOTE, "reason": "repeat", "changes": [{"op": "outbound", "source": "bath", "routes": []}]}], "outbound": {}},
    {"kind": "revise", "groups": [], "outbound": {"lamp": block(quote="unknown quote")}},
    {"kind": "revise", "groups": [], "outbound": {}},
    {"kind": "clarify", "groups": [], "outbound": {"lamp": block()}, "question": "Which condition?"},
])
def test_malformed_or_foreign_scoped_edits_fail_closed(raw):
    with pytest.raises(ValueError):
        normalize_source_repair(raw, original_packet=PACKET)


def test_allow_clarification_and_sourceless_edit_without_guessing_stages():
    question = {"kind": "clarify", "groups": [], "outbound": {}, "question": "Which temperature window?"}
    assert normalize_source_repair(question, original_packet=PACKET) == {
        "kind": "clarify", "changes": [], "goals": [], "question": question["question"]}
    draft = correction()
    draft["outbound"] = {}
    assert normalize_source_repair(draft, original_packet=PACKET)["changes"] == [SUMMARY]


def test_long_combined_reasons_are_preserved_without_extending_individual_or_edit_limits():
    draft = correction()
    first, second = "α" * 160, "β" * 150
    draft["groups"][0]["reason"] = first
    draft["outbound"]["lamp"]["reason"] = second
    draft["outbound"]["bath"]["reason"] = first
    canonical = normalize_source_repair(draft, original_packet=PACKET)
    assert canonical["goals"] == [{"quote": QUOTE, "reason": first + "\n" + second, "changes": [0, 1, 2]}]
    draft["outbound"]["lamp"]["reason"] = "β" * 161
    with pytest.raises(ValueError):
        normalize_source_repair(draft)
    draft = correction()
    draft["groups"][0]["changes"] = [SUMMARY] * 24
    with pytest.raises(ValueError):
        normalize_source_repair(draft)
