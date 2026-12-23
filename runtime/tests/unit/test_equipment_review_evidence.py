"""A terminal formatting retry cannot invent references or re-run a Skill."""
import pytest
from agents.equipment.decision import decide_equipment
from test_equipment_decision import state
from test_owner_native_decisions import route

REFS = ["task:configured","incoming:specimen_result","incoming:robot_task_result",
        "incoming:utm_verifications","workflow:terminal","diagnostics:latest"]
OFFER = {k:{"proposal_id":"abc"} for k in ("accept_workflow_result","request_operator","observe_workflow")}

@pytest.mark.parametrize("case",["valid","missing","duplicate","unknown","operator","bad_arguments","stop","changed","twice","other_action","empty"])
async def test_completed_equipment_proposal(case,tmp_path,monkeypatch):
    cfg={"success":True,"evidence_refs":list(REFS)}
    s=state()
    def select(defs,n):
        args={"proposal_id":"abc","reason":"Compare the supplied evidence.","evidence_refs":list(REFS)}
        if case=="operator":return "request_operator",dict(args,evidence_refs=[REFS[0]])
        if case=="bad_arguments":args["proposal_id"]="other"
        if case=="unknown":args["evidence_refs"]=["untrusted"]
        if n==1 and case in ("missing","stop","changed","twice","other_action","empty","duplicate"):
            args["evidence_refs"]=[] if case=="empty" else list(REFS[:-1])
            if case=="duplicate":args["evidence_refs"].append(REFS[0])
            if case=="stop":s.stop_requested=True
            if case=="changed":cfg["task"]="different"
        if n==2 and case=="twice":args["evidence_refs"]=REFS[1:]
        if n==2 and case=="other_action":return "observe_workflow",args
        return "accept_workflow_result",args
    ctx,posts=route("equipment",tmp_path,monkeypatch,select)
    res=await decide_equipment(s,ctx,phase="terminal_review",context=cfg,proposals=OFFER)
    assert posts, res.get("error")
    defs={d["function"]["name"]:d["function"]["parameters"]["properties"] for d in posts[0]["tools"]}
    assert defs["accept_workflow_result"]["evidence_refs"]["enum"]==[REFS]
    assert defs["request_operator"]["evidence_refs"]["minItems"]==1
    if case in ("valid","missing","duplicate","operator","empty"):
        assert res["status"]=="accepted",res.get("error")
        assert res["request"]["tool"]==("request_operator" if case=="operator" else "accept_workflow_result")
    else:assert res["status"]=="review_required"
    if case in ("missing","duplicate","twice","other_action","empty"):
        assert len(posts)==2
        assert posts[0]["tools"]==posts[1]["tools"]
        assert res["response_attempts"][0]["validation"] in ("missing_refs","duplicate_refs")
    else:assert len(posts)==1
    if case=="unknown":assert res["response_attempts"][0]["validation"]=="unoffered_ref"
    if case=="bad_arguments":assert res["response_attempts"][0]["validation"]=="proposal_mismatch"
