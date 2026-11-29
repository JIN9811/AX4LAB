from copy import deepcopy

import pytest

from agents.core.orchestrator.canvas_connections import canvas_delta, canvas_packet, canvas_schema, missing_sources
from tests.unit.test_operator_revision import example, revise


def route(target, when=None, default=True):
    return {"target": target, "when": when, "default_route": default, "reason": f"Evaluate {target}"}


def block(routes, old=None):
    return {"evidence": [0], "reason": "Honor the reviewed measurement order", "routes": routes,
            **({"replaces_default": old} if old else {})}


def response():
    return {"kind": "revise", "outbound": {
        "start": block([route("fit")], old="capture"),
        "fit": block([route("check"), route("capture","quality:inspect",False)]),
        "capture": block([route("fit"), route("check","quality:complete",False)])}}


def test_model_authors_all_source_tables_on_a_different_measurement_walk():
    inputs, previous = example()
    inputs["capabilities"]["fit"]["predicates"] = ["quality:inspect"]
    result, original, _ = revise([{"op":"itinerary","steps":[0,2,1,3,4]}],inputs=inputs,previous=previous)
    assert missing_sources(previous) == []
    assert missing_sources(result.candidate) == ["start","fit","capture"]
    packet = canvas_packet(original, result, ["start","fit","capture"])
    assert packet["itinerary"] == [s.model_dump(exclude_none=True) for s in result.candidate.steps]
    assert "previous" not in packet and "reference_graph" not in packet
    for foreign in ("protected_reference", "reference_graph", "historical_edges"):
        with pytest.raises(ValueError):
            canvas_packet({**original, foreign: ["made-up","path"]}, result, ["start","fit","capture"])
    schema = canvas_schema(packet)
    outbound = schema["anyOf"][0]["properties"]["outbound"]
    assert outbound["required"] == packet["required_sources"]
    entry = schema["$defs"][outbound["properties"]["start"]["$ref"].split("/")[-1]]
    assert "replaces_default" in entry["required"]
    assert entry["properties"]["replaces_default"]["enum"] == ["capture"]
    entry_routes = entry["properties"]["routes"]
    assert entry_routes["minItems"] == entry_routes["maxItems"] == 1
    branch = schema["$defs"][entry_routes["items"]["$ref"].split("/")[-1]]
    assert branch["properties"]["default_route"]["const"] is True
    raw = response()
    snapshot = deepcopy(raw)
    parsed = canvas_delta(packet, raw)
    assert raw == snapshot and [c["source"] for c in parsed["changes"]] == ["start","fit","capture"]
    assert [c["routes"] for c in parsed["changes"]] == [v["routes"] for v in raw["outbound"].values()]
    assert parsed["goals"][0]["changes"] == [0,1,2]
    assert parsed["goals"][0]["quote"] == packet["operator_evidence"][0]["quote"]
    assert canvas_delta(packet, {"kind":"clarify","question":"Which detector?"}) == {
        "kind":"clarify","question":"Which detector?","changes":[],"goals":[]}
    with pytest.raises(ValueError):
        canvas_packet(original, result, ["start","fit"])


def test_source_tables_cannot_hide_missing_old_guards_or_unpublished_state():
    inputs, previous = example()
    inputs["capabilities"]["fit"]["predicates"] = ["quality:inspect"]
    doc = previous.model_dump()
    doc["graph_edit"]["actions"].append({"op":"connect","source":"capture","target":"abort","when":"quality:repeat",
                                         "default_route":False,"reason":"Hold on invalid frame"})
    previous = type(previous).model_validate(doc)
    result, original, _ = revise([{"op":"itinerary","steps":[0,2,1,3,4]}],inputs=inputs,previous=previous)
    packet = canvas_packet(original,result,missing_sources(result.candidate))
    valid = response()
    valid["outbound"]["capture"]["routes"].append(route("abort","quality:repeat",False))
    assert len(canvas_delta(packet,valid)["changes"]) == 3
    for slot, bad in [
        ("start",block([route("fit")])),
        ("start",block([route("fit")],old="foreign")),
        ("fit",block([route("capture")],old="check")),
        ("fit",block([route("check"),route("capture","quality:repeat",False)])),
        ("capture",response()["outbound"]["capture"]),
        ("capture",block([route("fit"),route("check","quality:complete",False),route("abort","quality:complete",False)])),
        ("capture",block([route("fit"),route("abort","quality:repeat",False)])),
    ]:
        with pytest.raises(ValueError):
            canvas_delta(packet, {**valid, "outbound":{**valid["outbound"], slot:bad}})
    for extra in ({"question":"Keep these changes?"},{"groups":[]},{"itinerary":[]}):
        with pytest.raises(ValueError):
            canvas_delta(packet,{**valid,**extra})
    with pytest.raises(ValueError):
        canvas_delta(packet,{**valid,"outbound":{"start":valid["outbound"]["start"]}})


def test_repeated_visit_retains_all_walk_hops_at_their_original_source():
    inputs, previous = example()
    inputs["capabilities"]["fit"]["predicates"] = ["fit:inspect"]
    result, original, _ = revise([{"op":"itinerary","steps":[0,1,2,{"stage":"capture","purpose":"Verify repeat"},3,4]}],
                                 inputs=inputs,previous=previous)
    assert missing_sources(result.candidate) == ["fit","capture"]
    packet = canvas_packet(original,result,["fit","capture"])
    assert packet["desired_walk_targets"] == {"fit":["capture"],"capture":["fit","check"]}
    retained = {"fit":block([route("check"),route("capture","fit:inspect",False)]),
                "capture":block([route("fit"),route("check","quality:complete",False)])}
    assert canvas_delta(packet,{"kind":"revise","outbound":retained})["changes"][1]["routes"] == retained["capture"]["routes"]
    retained["capture"] = block([route("check")],old="fit")
    with pytest.raises(ValueError):
        canvas_delta(packet,{"kind":"revise","outbound":retained})
