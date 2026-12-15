from copy import deepcopy

import pytest


def case():
    scope={"source_policy":"operator_and_current_capabilities",
           "roles":{"entry":"idle","guard":"guardian","success":"complete","failure":"error"},
           "capabilities":{"instrument":{"predicates":["inspection:again"]},"guardian":{"predicates":["decision:stop"]}}}
    steps=[{"stage":name,"purpose":"Visit "+name} for name in ("idle","instrument","instrument","guardian","complete")]
    def port(target):
        return {"target":target,"reason":"Review "+target}
    graph={"title":"Inspection","outbound":{
        "idle":{"fallback":port("instrument"),"cases":[]},
        "instrument":{"fallback":port("guardian"),"cases":[{**port("instrument"),"when":"inspection:again"}]},
        "guardian":{"fallback":port("error"),"cases":[{**port("complete"),"when":"decision:stop"}]}}}
    return scope,steps,graph


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["corrected", "lost", "same", "dropped", "foreign"])
async def test_new_contract_failures_get_one_checked_repair_of_the_original(result):
    import json
    from types import SimpleNamespace
    from agents.core.orchestrator.agent import OrchestratorAgent
    from agents.core.orchestrator.experiment_route import ExperimentRouteProposal
    from app.inverse_route import _review_with_author
    from backends.llm_backend import LLMResponse
    from orchestrator.approval_binding import fingerprint
    from tests.unit.test_plan_revision_wire import fixed_plan

    scope, _, _ = case()
    scope.update(studies={}, knowledge_evidence={"sources": []}, equipment={"devices": []})
    scope["capabilities"] = {
        "inspection": {"predicates": ["next:arm", "next:equipment", "recheck:yes"],
                       "phase_contracts": {s: {"operation": s, "requires": [], "produces": []}
                                           for s in ("before", "after")}},
        "arm": {}, "equipment": {"evidence_outputs": ["result_file", "ready"]},
        "analysis": {"evidence_inputs": ["result_file"]}, "guardian": {"predicates": ["decision:stop"]}}
    plan = fixed_plan()
    plan["protocol"]["endpoints"][0]["method"] = "max"
    valid = plan["design_basis"]["handoffs"][0]
    plan["design_basis"]["handoffs"].append({**valid, "artifact": "ready"})
    visits = ["idle", "inspection", "arm", "inspection", "equipment", "analysis", "guardian", "complete"]
    plan["steps"] = [{"stage": stage, "purpose": "Visit " + stage} for stage in visits]

    def port(stage):
        return {"target": stage, "reason": "Review " + stage}

    routes = {s: {"fallback": port(t), "cases": []} for s, t in zip(visits, visits[1:])}
    routes["inspection"] = {"fallback": port("arm"), "cases": [{**port("equipment"), "when": "next:equipment"}]}
    routes["guardian"] = {"fallback": port("error"), "cases": [{**port("complete"), "when": "decision:stop"}]}
    plan["graph_edit"] = {"title": "Trial", "outbound": {s: r for s, r in routes.items() if s != "arm"}}
    request = "Review inspection before and after handling."

    def reply(doc, model="fixture"):
        return LLMResponse(text=json.dumps(doc), model=model, raw={"ax4lab_delivery": {
            "model": model, "provider": "vllm", "endpoint": "recorded"}})

    original = ExperimentRouteProposal.from_reply("original", reply(plan), inputs=scope,
        author_scope_digest=fingerprint({"request": request, "inputs": scope}))
    calls, events = [], []

    async def propose(*args, **kwargs):
        return original

    async def complete(role, prompt, **kwargs):
        packet = json.loads(prompt)
        calls.append(packet)
        changes = [{"op": "replace_routes", "value": deepcopy(routes)}]
        if len(calls) == 2:
            if result == "lost":
                raise TimeoutError()
            if result != "same":
                changes[0]["value"]["inspection"] = {"fallback": port("error"), "cases": [
                    {**port(dst), "when": "next:" + dst} for dst in ("arm", "equipment")]}
                changes.append({"op": "remove_handoff", "index": 1})
                if result == "dropped":
                    changes.append({"op": "remove_handoff", "index": 0})
        return reply({"kind": "amend", "changes": changes},
                     "other" if len(calls) == 2 and result == "foreign" else "fixture")

    async def progress(phase, graph):
        events.append((phase, graph))

    _, effective, _, graph, trace = await _review_with_author(
        propose, OrchestratorAgent().amend_experiment_route, SimpleNamespace(complete=complete),
        request, scope, None, None, 20, lambda: None, progress=progress)
    assert len(calls) == 2, trace["findings"]
    assert calls[0]["base"] == calls[1]["base"]
    assert calls[1]["inputs"] == calls[0]["inputs"]
    assert {f["code"] for f in trace["contract_repair"]["findings"]} == {
        "phase_signals_missing", "handoff_port_mismatch"}
    assert calls[1]["contract_repair"]["protected_fallbacks"]["inspection"] == ["error", "guardian"]
    assert calls[1]["contract_repair"]["handoffs"][1]["compatible"] == ["result_file"]
    assert graph and not graph.get("execution_enabled")
    assert sum(phase == "repairing_contract" for phase, _ in events) == 1
    assert events[-1] == ("checking_transitions", effective.graph_edit)
    if result == "corrected":
        assert trace["status"] == "revised" and not trace["findings"], trace
        assert [h.model_dump() for h in effective.design_basis.handoffs] == [valid]
        assert trace["contract_repair"]["outcome"] == "applied"
    else:
        assert trace["status"] == "held" and trace["findings"]
        assert len(effective.design_basis.handoffs) == 2
        assert trace["contract_repair"]["outcome"] != "applied"
    assert trace["amendment"]["merged_response_digest"] == fingerprint(effective.model_dump(exclude_none=True))


def test_authored_routes_preserve_each_exact_model_decision():
    from agents.core.orchestrator.route_table import expand_table
    scope,steps,graph=case()
    program=expand_table(graph,steps,scope)
    assert [a["stage"] for a in program["actions"] if a["op"]=="add_node"]==["instrument"]
    edges=[(a["source"],a["target"],a.get("when"),a["default_route"]) for a in program["actions"] if a["op"]=="connect"]
    assert edges==[("idle","instrument",None,True),("instrument","instrument","inspection:again",False),
                   ("instrument","guardian",None,True),("guardian","complete","decision:stop",False),("guardian","error",None,True)]
    changed=deepcopy(graph)
    changed["outbound"]["instrument"]["fallback"]={"target":"error","reason":"Hold"}
    assert expand_table(changed,steps,scope)["actions"]!=program["actions"]


@pytest.mark.parametrize("defect",["missing-source","fake-signal","shadow","unknown-node","conflicting-default-order"])
def test_table_never_supplies_an_omitted_or_unregistered_decision(defect):
    from agents.core.orchestrator.route_table import expand_table
    scope,steps,graph=case()
    source=graph["outbound"]["instrument"]
    if defect=="missing-source":del graph["outbound"]["idle"]
    if defect=="fake-signal":source["cases"][0]["when"]="decision:stop"
    if defect=="shadow":source["cases"].append(source["cases"][0])
    if defect=="unknown-node":source["fallback"]["target"]="other"
    if defect=="conflicting-default-order":source["fallback"].update(when="inspection:again",position=7)
    with pytest.raises(ValueError):
        expand_table(graph,steps,scope)


def test_amendment_addresses_expanded_actions_but_remains_bound_to_the_raw_table():
    import json
    from dataclasses import replace
    from agents.core.orchestrator.experiment_route import ExperimentRouteProposal
    from agents.core.orchestrator.route_amendment import AmendmentResponse, amendment_request, apply_amendment
    from backends.llm_backend import LLMResponse
    from orchestrator.approval_binding import fingerprint
    from tests.unit.test_plan_revision_wire import fixed_plan

    scope,steps,table=case()
    raw={**fixed_plan(),"steps":steps,"graph_edit":table}
    request="Please review the inspection"
    def reply(body):
        return LLMResponse(text=json.dumps(body),model="fixture",raw={"ax4lab_delivery":{
            "model":"fixture","provider":"vllm","endpoint":"recorded"}})
    initial=ExperimentRouteProposal.from_reply("issued",reply(raw),inputs=scope,
             author_scope_digest=fingerprint({"request":request,"inputs":scope}))
    packet,_=amendment_request(request,scope,initial,[{"code":"invalid_graph"},{"code":"initial_sampling_unresolved"}])
    from agents.core.orchestrator.experiment_route import amendment_operations
    assert "set_action_description" not in {item["properties"]["op"]["const"] for item in amendment_operations(packet["response_schema"])}
    assert packet["base"]["provider_json_digest"]==fingerprint(raw)
    assert packet["source_decisions"]["instrument"]==["instrument","guardian"]
    routes=packet["response_schema"]["properties"]["changes"]["anyOf"][1]["prefixItems"][0]
    assert routes["properties"]["op"]["const"]=="replace_routes"
    amendment=AmendmentResponse.from_reply(packet,reply({"kind":"amend","changes":[
        {"op":"replace_routes","value":{**table["outbound"],"idle":{"fallback":{"target":"instrument","reason":"Ask for inspection"},"cases":[]}}}]}))
    corrected=apply_amendment(initial,scope,amendment)
    assert corrected.graph_edit.actions[0]==initial.candidate.graph_edit.actions[0]
    assert corrected.graph_edit.actions[1].reason=="Ask for inspection"
    assert corrected.graph_edit.actions[2:]==initial.candidate.graph_edit.actions[2:]
    with pytest.raises(ValueError):
        apply_amendment(initial,scope,replace(amendment,effective_plan_digest="unrelated"))
    with pytest.raises(ValueError):
        amendment_request(request,scope,replace(initial,provider_text="{}"),[{"code":"invalid_graph"}])


def test_non_object_and_non_list_input_are_review_errors():
    from agents.core.orchestrator.experiment_route import normalize_authored_document
    scope,_,table=case()
    for value in ([], {"graph_edit":table, "steps":42}):
        with pytest.raises(ValueError):
            normalize_authored_document(value,scope)


def test_incomplete_authored_table_retains_only_submitted_review_edges():
    from agents.core.orchestrator.experiment_route import normalize_authored_document
    from agents.core.orchestrator.route_table import completion_contract, replace_routes
    scope,steps,table=case()
    del table["outbound"]["instrument"]
    plan=normalize_authored_document({"steps":steps,"graph_edit":table},scope)
    assert all(a["source"]!="instrument" for a in plan["graph_edit"]["actions"] if a["op"]=="connect")
    contract,visits=completion_contract(plan,scope)
    assert set(contract["required"])=={"instrument","guardian","idle"}
    assert visits["instrument"]==["instrument","guardian"]
    with pytest.raises(ValueError):
        replace_routes(plan,table["outbound"],scope)


@pytest.mark.parametrize("operator,expected", [
    ("If the result is unknown, stop for review.","guardian"),
    ("보고가 없으면 검사를 한 번 더 제안해.","instrument"),
])
def test_no_report_default_is_bound_to_the_grounded_operator_example(operator,expected):
    from agents.core.orchestrator.route_table import completion_contract, table_response_schema
    from graphs.behavior_review import exercise_examples
    scope,steps,graph=case()
    example={"quote":operator,"source":"instrument","signals":[],"expected":expected}
    scope["behavioral_intent"]={"kind":"examples","examples":[example]}
    initial=table_response_schema({"$defs":{},"properties":{}},scope)
    spec=initial["$defs"]["AgentRouteTable"]["properties"]["outbound"]["properties"]
    assert spec["instrument"]["properties"]["fallback"]["properties"]["target"]=={"const":expected}
    from agents.core.orchestrator.experiment_route import normalize_authored_document
    initial_plan=normalize_authored_document({"steps":steps,"graph_edit":graph},scope)
    repair,_=completion_contract(initial_plan,scope)
    required=repair["properties"]["instrument"]
    assert required["properties"]["fallback"]["properties"]["target"]=={"const":expected}
    mandatory=required["properties"]["cases"]["prefixItems"]
    assert [item["properties"]["target"]["const"] for item in mandatory]==[t for t in ("instrument","guardian") if t!=expected]
    assert "enum" in spec["guardian"]["properties"]["fallback"]["properties"]["target"]
    rows=[{"source":"instrument","target":expected,"default_route":True}]
    assert exercise_examples({"edges":rows},scope["capabilities"],[example])[0]["passed"]

def test_required_destinations_come_from_the_models_current_itinerary():
    from agents.core.orchestrator.route_table import completion_contract, expand_table
    scope,steps,table=case()
    plan={"steps":steps,"graph_edit":expand_table(table,steps,scope)}
    schema,_=completion_contract(plan,scope)
    variants=schema["properties"]["instrument"]["anyOf"]
    for variant in variants:
        props=variant["properties"]
        fallback=props["fallback"]["properties"]["target"]
        assert fallback["const"] in {"instrument","guardian"}
        required=[item["properties"]["target"]["const"] for item in props["cases"]["prefixItems"]]
        assert set(required)|{fallback["const"]}=={"instrument","guardian"}
    # Precedence can differ from the order in which the agent visits its stages.
    scope["capabilities"]["instrument"]["predicates"].append("inspection:bad")
    choice=table["outbound"]["instrument"]
    choice["cases"].append({"target":"error","when":"inspection:bad","reason":"Stop"})
    choice["case_order"]=["inspection:bad","inspection:again"]
    edges=[a for a in expand_table(table,steps,scope)["actions"] if a.get("source")=="instrument"]
    assert [a.get("when") for a in edges]==["inspection:bad","inspection:again",None]
