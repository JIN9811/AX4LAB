import pytest
import json

from agents.core.orchestrator.operating_notes import author_packet, edit_schema, read_notes, verify_notes
from tests.unit.test_operator_revision import example


def test_each_selected_link_cites_its_own_clause_and_compiled_priority():
    from agents.core.orchestrator.operating_notes import decision_clauses

    request = "[capture] Repeat a saturated image | Otherwise fit the spectrum."
    routes = [{"when":"quality:repeat","target":"capture","default_route":False,"reason":"Acquire an unsaturated image."},
              {"when":None,"target":"fit","default_route":True,"reason":"Fit the valid spectrum."}]
    operations = [{"op":"outbound","source":"capture","routes":routes}]
    actions = [{"op":"add_node","stage":"fit"}, *[dict(r,op="connect",source="capture") for r in routes]]
    assert decision_clauses(request,operations,actions) == {
        "1":{"quote":"Repeat a saturated image","position":1},
        "2":{"quote":"Otherwise fit the spectrum.","position":2}}
    assert not decision_clauses(request, operations, list(reversed(actions)))
    assert not decision_clauses(request, operations, [actions[0], actions[1], dict(actions[2],target="abort")])


def test_scoped_provider_receipt_rechecks_exact_review_findings_and_parent():
    from agents.core.orchestrator.operator_revision import OperatorRevision, operator_revision_request
    from backends.llm_backend import LLMResponse
    from orchestrator.approval_binding import fingerprint

    inputs, old = example()
    parent = fingerprint({"revision": 4})
    note = "[fit] Send the fitted result directly to review."
    answer = {"kind":"proposal", "text":old.summary}
    findings = [{"code":"open_measurement","detail":"Check calibration before execution."}]
    packet, _ = operator_revision_request(note, inputs, old, parent, findings, answer_to=answer)
    assert packet["findings"] == findings
    document = {"kind":"revise", "changes":[{"op":"outbound","source":"fit","routes":[
        {"when":None,"target":"check","default_route":True,"reason":"Review the fit."}]}],
        "goals":[{"quote":"Send the fitted result","changes":[0],"reason":"Follow the requested handoff."}]}
    response = LLMResponse(model="recording", text=json.dumps(document), raw={
        "choices":[{"finish_reason":"stop","message":{}}], "ax4lab_delivery":{
            "provider":"vllm","endpoint":"recorded","model":"recording","response_id":"optics-test"}})
    digest = fingerprint(packet)
    result = OperatorRevision.from_reply(packet,response,previous=old,inputs=inputs,parent_digest=parent,
                                         expected_packet_digest=digest,answer_to=answer)
    assert result.operations == document["changes"] and result.packet_digest == digest
    with pytest.raises(ValueError,match="sealed"):
        OperatorRevision.from_reply({**packet,"findings":[]},response,previous=old,inputs=inputs,parent_digest=parent,
                                    expected_packet_digest=digest,answer_to=answer)


def test_optics_notes_bind_public_scope_and_keep_distinct_cases_and_attributions():
    inputs, old = example()
    message = "[capture] Retry saturation | Fit the normal reading.\n[fit] Send the fitted result for review."
    notes = read_notes(message)
    packet = author_packet({"operation":"revise_experiment_graph","base":{},"request":message,"roles":inputs["roles"]},
                           old, inputs["capabilities"], notes)
    schema = edit_schema(packet)["anyOf"][0]["properties"]["changes"]["prefixItems"]
    assert len(schema) == 2 and schema[0]["properties"]["routes"]["minItems"] == 2
    assert "quality:repeat" in schema[0]["properties"]["routes"]["items"]["properties"]["when"]["enum"]
    assert "quality:repeat" not in schema[1]["properties"]["routes"]["items"]["properties"]["when"]["enum"]
    routes = [{"op":"outbound","source":"capture","routes":[{"when":"quality:repeat","default_route":False,"target":"capture"},
              {"when":None,"default_route":True,"target":"fit"}]},
              {"op":"outbound","source":"fit","routes":[{"when":None,"default_route":True,"target":"check"}]}]
    goals = [{"quote":"Retry saturation","changes":[0]},{"quote":"Send the fitted result","changes":[1]}]
    verify_notes(packet,{"kind":"revise","changes":routes,"goals":goals})
    with pytest.raises(ValueError,match="own operator note"):
        verify_notes(packet,{"changes":routes,"goals":[{**goals[1],"changes":[0]}]})
    with pytest.raises(ValueError,match="exactly the named"):
        verify_notes(packet,{"changes":routes[:1],"goals":goals})
    with pytest.raises(ValueError,match="distinct cases"):
        verify_notes(packet,{"changes":[{**routes[0],"routes":routes[0]["routes"][:1]},routes[1]],"goals":goals})
    with pytest.raises(ValueError,match="unknown or terminal"):
        author_packet(packet,old,inputs["capabilities"],{"not_registered":"Take a reading."})
    assert not read_notes("Take two samples and compare the results.")


def test_walk_can_revisit_only_existing_visits_within_the_product_itinerary_limit():
    from agents.core.orchestrator.operator_revision import Itinerary, _materialize

    inputs, old = example()
    message = "[walk] Take a second optical reading before fitting."
    packet = author_packet({"request":message,"roles":inputs["roles"]},old,inputs["capabilities"],read_notes(message))
    schema = edit_schema(packet)["anyOf"][0]["properties"]["changes"]["prefixItems"][0]
    insert, whole = schema["anyOf"]
    assert whole["properties"]["steps"]["maxItems"] == Itinerary.model_json_schema()["properties"]["steps"]["maxItems"]
    assert insert["properties"]["after"]["enum"] == list(range(len(old.steps)-1))
    positions, visit = whole["properties"]["steps"]["items"]["anyOf"]
    assert positions["enum"] == list(range(len(old.steps))) and "capture" in visit["properties"]["stage"]["enum"]
    revision = Itinerary(op="itinerary",steps=[0,1,{"stage":"capture","purpose":"Confirm the second reading."},2,3,4])
    updated, _, _ = _materialize(old,[revision],inputs)
    assert updated.graph_edit == old.graph_edit and len(updated.steps) == len(old.steps)+1
    with pytest.raises(ValueError,match="distinct positions"):
        _materialize(old,[Itinerary(op="itinerary",steps=[0,1,1,2,3,4])],inputs)
    assert 10 not in positions["enum"]
