"""An English conversation must survive provider routing, an operator edit and a restored IDE review."""
import pytest

from tests.unit.test_inverse_live import pending, reopen
from tests.unit.test_operator_guided_build import recorded_operator
from tests.unit.test_plan_revision_wire import fixed_plan
from tests.unit.test_primary_planning_backend import planning_clients


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("provider", ["vllm", "openai"])
async def test_english_question_plan_edit_and_restore(monkeypatch,tmp_path,planning_clients,provider):
    ask = ("Compare peak compressive force in N for two prepared coupon materials under the same compression. "
           "Ask me how many specimens to use before drafting the plan.")
    query = "How many independent coupons per material should we measure?"
    initial = "2"
    edit = "Use three independent coupons per material instead."
    purposes = {"idle":"Review the goal","equipment":"Collect the force curve","analysis":"Extract peak force",
                "guardian":"Review the result","complete":"Finish the comparison"}
    doc = fixed_plan()
    doc.update(language="en",summary="Compare the peak force of the two materials.")
    doc["protocol"].update(question="Which material has the higher peak force?",factors=["material"],
                           comparison="Compare the two prepared materials.",sampling="Use two coupons per material.",
                           replicates=2,limitations=["A small sample cannot establish a population difference."])
    doc["protocol"]["endpoints"][0]["method"]="peak_force.v1"
    doc["graph_edit"]["title"]="Prepared coupon comparison"
    for step in doc["steps"]:
        step["purpose"]=purposes[step["stage"]]
    for action in doc["graph_edit"]["actions"]:
        if action["op"]=="add_node":
            action["purpose"]=purposes[action["stage"]]
        else:
            action["reason"]=purposes[action["target"]]

    # The fixture describes its own fixed comparison. Every destination is part of the provider reply.
    doc["graph_edit"] = {"title":"Prepared coupon comparison", "outbound":{
        source:{"fallback":{"target":target,"reason":purposes[target]},"cases":[]}
        for source,target in (("idle","equipment"),("equipment","analysis"),("analysis","guardian"),("guardian","complete"))}}

    def model(p, _):
        op=p["operation"]
        if op=="classify_chat_request":
            revise=p["message"]==edit
            return {"intent":"revise_route_draft" if revise else "infer_experiment_route",
                    "pending_id":p["pending_id"] if revise else None,"reason":"Recorded English intent."}
        if op=="interpret_experiment_behavior":
            if p["operator_text"]==ask:
                return {"kind":"clarify","language":"en","examples":[],"explanation":query}
            assert p["conversation_language"]=="en"
            return {"kind":"protocol_only","examples":[],"explanation":"The operator specifies the sampling protocol."}
        if op=="infer_experiment_graph":
            assert p["request"]==initial and query in str(p["inputs"]["planning_brief"])
            assert p["inputs"]["conversation_language"]=="en"
            assert p["inputs"]["studies"]=={} and not p["inputs"]["knowledge_evidence"]["sources"]
            if provider=="openai":
                outbound=dict(doc["graph_edit"]["outbound"])
                del outbound["equipment"]
                return {**doc,"graph_edit":{**doc["graph_edit"],"outbound":outbound}}
            return doc
        if op=="amend_experiment_graph":
            assert provider=="openai" and p["source_decisions"]["equipment"]==["analysis"]
            assert not any(a.get("source")=="equipment" for a in p["proposal"]["graph_edit"]["actions"])
            return {"kind":"amend","changes":[{"op":"replace_routes","value":doc["graph_edit"]["outbound"]}]}
        assert op=="revise_experiment_graph",op
        assert p["request"]==edit and p["previous"]["protocol"]["replicates"]==2
        return {"kind":"revise","changes":[{"op":"protocol","field":"replicates","value":3},
                  {"op":"protocol","field":"sampling","value":"Use three independent coupons per material."}],
                "goals":[{"quote":edit,"changes":[0,1],"reason":"The operator explicitly revised replication."}]}

    async with recorded_operator(monkeypatch,tmp_path,planning_clients,provider,scripted_reply=model) as live:
        first=pending((await live.post(ask)).json())
        assert first["description"]==query and first["request"]["draft"]["language"]=="en"
        original=pending((await live.post(initial,expected=first["pending_id"])).json())
        previous=original["request"]["draft"]
        if provider=="openai":
            assert previous["inverse_design"]["structured_review"]["amendment_outcome"]=="applied"
        assert previous["inverse_design"]["provider_json_digest"] != previous["inverse_design"]["response_digest"]
        assert previous["language"]=="en" and previous["authored_graph"]["execution_enabled"] is False
        changed=pending((await live.post(edit,expected=original["pending_id"])).json())["request"]["draft"]
        assert changed["language"]=="en" and changed["parent_digest"]==previous["digest"]
        assert changed["inverse_design"]["proposed_protocol"]["replicates"]==3
        assert changed["inverse_design"]["program"]==previous["inverse_design"]["program"]
        restored=reopen(monkeypatch,live.controller,live.session)
        assert restored._planning_pending_request()["request"]["draft"]["digest"]==changed["digest"]
        review=await live.editor(changed["digest"])
        assert review.status_code==200 and review.json()["compilation_status"]=="compiled"
