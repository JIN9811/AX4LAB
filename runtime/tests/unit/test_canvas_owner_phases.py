"""Check what an authenticated second author can see when one owner has multiple visits."""
from copy import deepcopy

import pytest

from agents.core.orchestrator.canvas_connections import canvas_packet, canvas_schema, missing_sources
from tests.unit.test_operator_revision import example, revise


CASES = [
    ("optics", "take_reference", "take_spectrum", "calibration.v1", "spectrum.v1", "power", "mW"),
    ("compression", "inspect_placement", "inspect_clearance", "sample_pose.v1", "empty_fixture.v1", "peak_force", "N"),
]


def phase(operation, requirement, result):
    return {"operation": operation, "purpose": "Background text outside the routing contract.",
            "requires": [requirement], "produces": [result], "private_note": "Never send this note."}


def authored_turn(case, *, registration=None):
    domain, first_op, other_op, first_result, other_result, metric, unit = case
    inputs, opt = example()
    plan = opt.model_dump()
    sensor = domain + "_sensor"
    plan["summary"] = "Compare specimens using " + metric
    plan["protocol"]["endpoints"] = [{"stage":sensor, "metric":metric, "unit":unit}]
    plan["graph_edit"]["title"] = domain
    for obj in plan["steps"] + plan["graph_edit"]["actions"]:
        for key in ("stage", "source", "target"):
            if obj.get(key) == "capture":
                obj[key] = sensor
    plan["steps"][1]["operation"] = first_op
    inputs["capabilities"][sensor] = inputs["capabilities"].pop("capture")
    target = inputs["capabilities"][sensor]
    target.update(operations=[first_op,other_op], phase_contracts={
        "initial_read":phase(first_op, "reviewed_spec.v1", first_result),
        "repeat_read":phase(other_op, first_result, other_result)},
        availability={first_op:{"status":"ready"}}, secret="not an owner contract")
    # This other owner is in the real reviewed walk but has no deficient outgoing connection.
    inputs["capabilities"]["fit"].update(operations=["unrelated_op"], phase_contracts={
        "hidden": phase("unrelated_op", "unrelated.v1", "other.v1")})
    if registration is not None:
        registration(target)
    previous = type(opt).model_validate(plan)
    visit = {"stage":sensor, "purpose":"Make the second registered observation.", "operation":other_op}
    result, original, _ = revise([{"op":"itinerary","steps":[0,1,visit,2,3,4]}],inputs=inputs,previous=previous)
    assert missing_sources(result.candidate) == [sensor]
    return result, original, sensor


@pytest.mark.parametrize("case", CASES, ids=["optical_spectra","mechanical_compression"])
def test_deficient_owner_has_its_own_registered_operations_and_phase_evidence(case):
    result, original, sensor = authored_turn(case)
    frozen = deepcopy(original)
    packet = canvas_packet(original, result, [sensor])
    assert packet["owners"]["fit"] == {}
    facts = packet["owners"][sensor]
    registered = original["owners"][sensor]
    assert set(facts) == {"operations","phase_contracts","evidence_inputs","evidence_outputs","predicates"}
    assert facts["operations"] == registered["operations"]
    assert facts["phase_contracts"] == {
        name:{k:p[k] for k in ("operation","requires","produces")} for name,p in registered["phase_contracts"].items()}
    assert packet["desired_walk_targets"][sensor] == [sensor,"fit"]
    assert [v["operation"] for v in packet["itinerary"] if v["stage"] == sensor] == registered["operations"]
    assert len(canvas_schema(packet)["anyOf"][0]["properties"]["outbound"]["properties"]) == 1
    assert "first matching" in packet["instruction"] and "can coexist" in packet["instruction"]
    assert "ready_operations" not in facts and "not proof" in packet["instruction"]
    facts["phase_contracts"]["initial_read"]["requires"].append("foreign.v1")
    facts["operations"].clear()
    assert original == frozen


def test_missing_phase_declaration_stays_absent():
    result, original, sensor = authored_turn(CASES[0], registration=lambda owner: owner.pop("phase_contracts"))
    packet = canvas_packet(original, result, [sensor])
    assert packet["owners"][sensor]["operations"] == original["owners"][sensor]["operations"]
    assert "phase_contracts" not in packet["owners"][sensor]


def test_inconsistent_phase_cannot_be_published_as_an_available_operation():
    def inconsistent(owner):
        owner["phase_contracts"]["initial_read"]["operation"] = "foreign_operation"
    result, original, sensor = authored_turn(CASES[1], registration=inconsistent)
    with pytest.raises(ValueError):
        canvas_packet(original, result, [sensor])
