from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest
from app.plan_obligations import plan_obligations
from agents.core.orchestrator.experiment_route import ExperimentRouteProposal, amendment_operations
from agents.core.orchestrator.route_amendment import AmendmentResponse, amendment_request, apply_amendment
from backends.llm_backend import LLMResponse
from orchestrator.approval_binding import fingerprint
from tests.unit.test_plan_revision_wire import fixed_plan


def example(language):
    roles = dict(entry="idle", guard="audit", success="end", failure="failed")
    capabilities = {
        "tune":{"operations":["sample", "fit"], "phase_contracts":{
            "first":{"purpose":"sample_unobserved_parameter_point", "operation":"sample", "requires":["bounds"], "produces":["seed"]},
            "later":{"purpose":"choose_candidate_from_eligible_observation", "operation":"fit", "requires":["loss.v1","admitted"], "produces":["candidate.v1"]}}},
        "design":{"evidence_inputs":["candidate.v1", "seed"]}, "measure":{"evidence_outputs":["loss.v1"]},
        "audit":{"predicates":["decision:continue","decision:stop","decision:error"]}}
    scope = {"roles":roles,"capabilities":capabilities,"studies":{},"source_policy":"operator_and_current_capabilities"}
    req = "유효한 새 측정 결과로만 다음 형상을 골라." if language=="ko" else "Choose the next geometry only after a valid new measurement."
    plan=fixed_plan()
    stages=["idle","tune","design","measure","audit","end"]
    plan.update(language=language,steps=[{"stage":s,"purpose":"Review "+s} for s in stages],
                design_basis={"sampling_mode":"adaptive","initial_observations":"none","handoffs":[
                    {"producer":"measure","artifact":"loss.v1","consumer":"tune","use":"next_trial"},
                    {"producer":"tune","artifact":"candidate.v1","consumer":"design","use":"next_trial"}]})
    plan["protocol"]["endpoints"]=[{"stage":"measure","metric":"loss","unit":"1","method":"test"}]
    port=lambda dest:{"target":dest,"reason":"Review "+dest}
    table={s:{"fallback":port(t),"cases":[]} for s,t in zip(stages,stages[1:])}
    plan["graph_edit"]={"title":"Coupon damping","outbound":deepcopy(table)}
    def response(doc):
        return LLMResponse(text=json.dumps(doc),model="fixture",raw={"ax4lab_delivery":{
            "model":"fixture","provider":"vllm","endpoint":"recorded"}})
    initial=ExperimentRouteProposal.from_reply("original",response(plan),inputs=scope,
                author_scope_digest=fingerprint({"request":req,"inputs":scope}))
    findings=plan_obligations(scope,initial.candidate.model_dump(exclude_none=True))
    packet,_=amendment_request(req,scope,initial,findings)
    return initial, scope, table, response, findings, packet


@pytest.mark.parametrize("language",["ko","en"])
def test_agent_binds_first_sample_and_authors_the_real_feedback_branch(language):
    initial,scope,table,response,findings,packet=example(language)
    assert "adaptive_feedback_unproven" in {f["code"] for f in findings}
    assert "initial_sampling_unresolved" in {f["code"] for f in findings}
    assert packet["observation_dependency"]["seed_visit"]==1
    assert packet["observation_dependency"]["admission"]==["loss.v1","admitted"]
    assert "set_initial_operation" in {x["properties"]["op"]["const"] for x in amendment_operations(packet["response_schema"])}
    table["audit"]={"fallback":{"target":"failed","when":"decision:error","position":2,"reason":"Hold"},
                    "cases":[{"target":"tune","when":"decision:continue","reason":"Acquire after measurement"},
                             {"target":"end","when":"decision:stop","reason":"Finish"}]}
    changes=[{"op":"replace_routes","value":table},{"op":"set_initial_operation","index":1,"value":"sample"}]
    rev=AmendmentResponse.from_reply(packet,response({"kind":"amend","changes":changes}))
    corrected=apply_amendment(initial,scope,rev).model_dump(exclude_none=True)
    assert corrected["steps"][1]["operation"]=="sample"
    assert not plan_obligations(scope,corrected)
    for bad_index,bad_op in ((2,"sample"),(1,"fit")):
        bad=deepcopy(changes);bad[1].update(index=bad_index,value=bad_op)
        with pytest.raises(ValueError):
            apply_amendment(initial,scope,AmendmentResponse.from_reply(packet,response({"kind":"amend","changes":bad})))
    broken=deepcopy(corrected)
    for action in broken["graph_edit"]["actions"]:
        if action.get("when")=="decision:continue":action["target"]="end"
    assert "adaptive_feedback_unproven" in {f["code"] for f in plan_obligations(scope,broken)}


def test_registered_seed_is_not_inferred_from_the_number_of_rows_or_free_text():
    initial,scope,_,_,_,_=example("en")
    plan=initial.candidate.model_dump(exclude_none=True)
    plan["design_basis"]["initial_observations"]="new"
    plan["protocol"]["sampling"]="Start without fitting, then learn from measurements."
    assert "initial_sampling_unresolved" in {f["code"] for f in plan_obligations(scope,plan)}


def test_numerical_loop_does_not_consume_stop_as_feedback():
    from agents.core.orchestrator.route_amendment import AmendmentResponse, apply_amendment
    original,scope,table,response,_,packet=example("en")
    table["audit"]={"fallback":{"target":"failed","reason":"hold"}, "cases":[
        {"target":"end","when":"decision:continue","reason":"finish"},
        {"target":"tune","when":"decision:stop","reason":"fit"}]}
    body={"kind":"amend","changes":[{"op":"replace_routes","value":table},
                                    {"op":"set_initial_operation","index":1,"value":"sample"}]}
    with pytest.raises(ValueError, match="stop|terminal"):
        apply_amendment(original,scope,AmendmentResponse.from_reply(packet,response(body)))


def test_seed_and_purpose_share_a_visit_without_overwriting_either_field():
    from agents.core.orchestrator.route_amendment import AmendmentResponse, apply_amendment
    initial,scope,table,response,_,packet=example("ko")
    table["audit"]={"fallback":{"target":"failed","when":"decision:error","position":2,"reason":"Hold"},
                    "cases":[{"target":"tune","when":"decision:continue","reason":"Acquire"},
                             {"target":"end","when":"decision:stop","reason":"Finish"}]}
    changes=[{"op":"replace_routes","value":table},{"op":"set_initial_operation","index":1,"value":"sample"},
             {"op":"set_step_purpose","index":1,"value":"Collect an independent starting sample"}]
    def corrected(edits):
        reply=response({"kind":"amend","changes":edits})
        return apply_amendment(initial,scope,AmendmentResponse.from_reply(packet,reply))
    result=corrected(changes)
    assert (result.steps[1].operation,result.steps[1].purpose)==("sample",changes[-1]["value"])
    with pytest.raises(ValueError,match="Conflicting"):
        corrected(changes + [changes[-1]])


def test_unrelated_graph_repair_keeps_existing_guard_and_sampling_contract():
    from agents.core.orchestrator.route_amendment import _targets
    initial,scope,_,_,_,_=example("en")
    original=initial.candidate.model_dump(exclude_none=True)
    original["steps"][1]["operation"]="sample"
    targets,_=_targets(scope,original,[{"code":"invalid_graph"}],table=True)
    assert "set_initial_operation" not in targets
    # A compatible, unflagged guard can keep its own published fallback policy.
    assert "anyOf" in targets["replace_routes"].schema["properties"]["audit"]
