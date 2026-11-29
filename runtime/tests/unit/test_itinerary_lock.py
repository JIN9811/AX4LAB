from copy import deepcopy

import pytest

from agents.core.orchestrator.itinerary_lock import constrain_walk_schema, expand_walk_reference, repair_walk_scope
from agents.core.orchestrator.indexed_repair import indexed_repair_schema
from agents.core.orchestrator.source_repair import source_repair_schema
from orchestrator.approval_binding import fingerprint
from tests.unit.test_operator_revision import example


def sample():
    inputs, previous = example()
    owners = deepcopy(inputs["capabilities"])
    owners["capture"]["operations"] = ["scan"]
    packet = {"roles":inputs["roles"],"previous":previous.model_dump(exclude_none=True),
              "owners":owners,"request":"Keep the calibrated rerun."}
    walk = {"op":"itinerary","steps":[0,1,{"stage":"capture","operation":"scan","purpose":"Calibration repeat"},2,3,4]}
    primary = {"kind":"revise","changes":[{"op":"protocol","field":"replicates","value":"wrong"},walk]}
    errors = [{"code":"invalid_replicates","path":"/changes/0/value"},
              {"code":"missing_itinerary_connection","path":"/changes/1/steps/2"}]
    return packet,primary,errors


def test_bound_reference_preserves_the_actual_primary_walk_in_both_source_formats():
    p,d,issues = sample()
    lock = repair_walk_scope(p,d,issues)
    assert lock == {"policy":"retain_primary_itinerary","edit_index":1,
                    "itinerary_digest":fingerprint(d["changes"][1]),"step_count":6}
    keyed={"kind":"revise","outbound":{},"groups":[
        {"quote":"calibrated","reason":"Preserve calibration visit","changes":[{"op":"retain_itinerary"}]}]}
    indexed={"kind":"revise","outbound":{},"groups":[],"itinerary":{"evidence":[0],"reason":"Keep repeat","retain":True}}
    for fmt, fn, raw in (("source_keyed.v1",source_repair_schema,keyed),("source_indexed.v2",indexed_repair_schema,indexed)):
        schema=fn(p)
        assert constrain_walk_schema(schema,fmt,None) == schema
        locked=constrain_walk_schema(schema,fmt,lock)
        assert locked != schema and schema == fn(p)
        frozen = deepcopy(raw)
        doc=expand_walk_reference(raw,fmt,lock,d)
        assert frozen == raw
        if fmt == "source_keyed.v1":
            assert doc["groups"][0]["changes"][0] == d["changes"][1]
            assert doc["groups"][0]["changes"][0] is not d["changes"][1]
        else:
            assert doc["itinerary"] == {"evidence":[0],"reason":"Keep repeat","steps":d["changes"][1]["steps"]}
        clarify={"kind":"clarify","outbound":{},"groups":[],"question":"Which scientific metric?"}
        assert expand_walk_reference(clarify,fmt,lock,d) == clarify
        for invalid in ({"kind":"revise","outbound":{},"groups":[]},{**raw,"question":"More edits?"},
                        {**raw,"kind":"clarify","question":"More information?"}):
            with pytest.raises(ValueError):
                expand_walk_reference(invalid,fmt,lock,d)
        with pytest.raises(ValueError):
            expand_walk_reference(raw,fmt,lock,{"kind":"revise","changes":[{},{"op":"itinerary","steps":[0,1]}]})
    for bad in (d["changes"][1],{"op":"retain_itinerary","steps":[]}):
        item=deepcopy(keyed)
        item["groups"][0]["changes"][0]=bad
        with pytest.raises(ValueError):
            expand_walk_reference(item,"source_keyed.v1",lock,d)
    duplicated=deepcopy(keyed)
    duplicated["groups"]*=2
    with pytest.raises(ValueError):
        expand_walk_reference(duplicated,"source_keyed.v1",lock,d)
    with pytest.raises(ValueError):
        expand_walk_reference({**indexed,"itinerary":{"evidence":[0],"reason":"overwrite","steps":[0,1]}},
                              "source_indexed.v2",lock,d)


@pytest.mark.parametrize("steps",[[0,1,1,3,4],[0,2,8,3,4],[1,2,3,4],[0,2,3],[0,2,4,3,4],
    [0,{"stage":"unknown","purpose":"invent"},3,4],[0,{"stage":"capture","purpose":"measure","operation":"unregistered"},3,4],
    [0,{"stage":"fit","purpose":"measure"},4],[0,2,False,3,4]])
def test_lock_requires_a_structurally_complete_registered_walk(steps):
    p,d,issues=sample()
    d["changes"][1]["steps"]=steps
    assert repair_walk_scope(p,d,issues) is None


def test_direct_walk_defect_reopens_the_walk_but_unrelated_or_connection_findings_do_not():
    p,d,issues=sample()
    assert repair_walk_scope(p,d,issues+[{"code":"unresolved_itinerary_step","path":"/changes/1/steps/2"}]) is None
    assert repair_walk_scope(p,d,issues+[{"code":"unknown","path":"/changes/1"}]) is None
    assert repair_walk_scope(p,d,issues+[{"code":"uncovered_edits","path":"/changes"}])
    d["changes"].append(deepcopy(d["changes"][1]))
    assert repair_walk_scope(p,d,issues) is None
