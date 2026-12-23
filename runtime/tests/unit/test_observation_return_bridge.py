"""A closed, first pickup observation can only be retried by its owning scope."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from device_bridges.lerobot import saved_runs as bridge

PROOF = "observation_return_proof"


def case(arm):
    task = dict(task_id=f"printer-scale-utm-{arm}",revision=13,target="physical",mode="planning")
    research = dict(run_id="r",experiment_id="e",specimen_id="s",loop_id="loop-0",print_job_id="77")
    request = dict(mtc_task=task,research=research,dry_run=False,confirm_live_execute=True,runtime_mode="live")
    grant = dict(source="a"*32,approval="b"*32,operator_confirmed=True,observation_return_proof="c"*64)
    row = dict(id=grant["source"],execution_target="physical",research=dict(research,target="physical"),
               task_id=task["task_id"],revision=13,mode="planning",status="FAILED",plan_only=False,
               xml_sha256=bridge.hashlib.sha256(b"<tree/>").hexdigest(),started_at="t1",finished_at="t2",
               error="pre-grasp rejection",message="pre-grasp rejection",node_states={"pickup":"FAILURE"})
    failed = {**deepcopy(row),PROOF:grant[PROOF]}
    ack = {**deepcopy(row),PROOF:grant[PROOF],"id":"d"*32,"status":"STARTING","retry_of":grant["source"],
           "retry_approval":grant["approval"],"started_at":"t3","finished_at":None,"error":"","message":""}
    backend = dict(connected=True,ready=True,busy=False,unresolved=False,recovery_required=False,mode="planning",
                   environment="physical",research_binding=1,execution_recovery=dict(state="ready",home_hold=True))
    return SimpleNamespace(req=request, grant=grant, failed=failed, history=[row], ack=ack, posts=[],
                           state=dict(active_run=None, backend=backend))


def install(monkeypatch, data, timeout=None):
    async def http(method,path,target,body=None):
        assert target=="physical"
        if method=="POST":
            assert path=="/runs"
            data.posts.append(body)
            if timeout:
                data.history.insert(0,data.ack)
                raise bridge.HTTPException(timeout,"lost ack")
            return data.ack
        assert method=="GET"
        if path=="/status":return data.state
        if path=="/runs":return dict(runs=list(data.history))
        if path.startswith("/tasks/"):return dict(task=dict(id=path.split("/")[-1]),revision=13)
        assert path=="/runs/"+data.grant["source"]
        return data.failed
    monkeypatch.setattr(bridge,"_request",http)
    monkeypatch.setattr(bridge,"task_model",lambda: SimpleNamespace(to_xml=lambda *args,**kw:"<tree/>"))
    monkeypatch.setattr(bridge,"_pickup_node",lambda task:{"node_id":"pickup"})


@pytest.mark.asyncio
@pytest.mark.parametrize("arm",["right","left"])
@pytest.mark.parametrize("timeout",[None,502,504])
async def test_same_receipt_one_post_and_readonly_failure(monkeypatch,arm,timeout):
    data=case(arm)
    install(monkeypatch,data,timeout)
    original = await bridge._call("status",dict(data.req,robot_run_id=data.grant["source"]))
    assert original[PROOF]==data.grant[PROOF] and original["status"]=="FAILED"
    assert not data.posts
    with bridge.scene_scope(data.grant,data.req):
        response=await bridge._call("start",data.req)
        assert response[PROOF]==data.grant[PROOF]
        assert response["retry_of"]==original["robot_run_id"] and response["retry_approval"]==data.grant["approval"]
        assert response["robot_run_id"]!=original["robot_run_id"]
        with pytest.raises(ValueError):await bridge._call("start",data.req)
    assert len(data.posts)==1 and data.posts[0]["scene_retry"]==data.grant


@pytest.mark.asyncio
@pytest.mark.parametrize("fault",[
    "unscoped","unconfirmed","empty","made_up","invalid","mixed","active","unresolved","busy",
    "disconnected","not_ready","attached","fault","lost_home","stale","changed_task","changed_proof",
    "wrong_target","wrong_job","wrong_source","wrong_approval","wrong_revision","already_retried",
    "intervening","multiple","changed_xml","plan_only","unknown","unfinished","changed_request",
    "past_pick","mismatched_archive","wrong_mode","missing_proof","wrong_status",
])
async def test_never_post_if_scope_or_evidence_changed(monkeypatch,fault):
    data=case("left")
    install(monkeypatch,data)
    g,f,b = data.grant,data.failed,data.state["backend"]
    if fault=="unscoped":
        with pytest.raises(ValueError):await bridge._call("start",dict(data.req,scene_retry=g))
        assert not data.posts
        return
    if fault=="unconfirmed":g["operator_confirmed"]=False
    if fault=="empty":g[PROOF]=f[PROOF]=None;f["scene_retry_eligible"]=True
    if fault=="made_up":g[PROOF]="d"*64
    if fault=="invalid":g[PROOF]=f[PROOF]="bad"
    if fault=="mixed":g["empty_return_review"]="f"*64
    if fault=="active":data.state["active_run"]={"id":"x"}
    if fault=="unresolved":b["unresolved"]=True
    if fault=="busy":b["busy"]=True
    if fault=="disconnected":b["connected"]=False
    if fault=="not_ready":b["ready"]=False
    if fault=="attached":b["attachment"]="object"
    if fault=="fault":b["recovery_required"]=True
    if fault=="lost_home":del b["execution_recovery"]["home_hold"]
    if fault=="stale":b["execution_recovery"]["state"]="stale"
    if fault=="changed_task":f["task_id"]="another"
    if fault=="changed_proof":f[PROOF]="a"*64
    if fault=="wrong_target":f["execution_target"]="isaac"
    if fault=="wrong_job":f["research"]["print_job_id"]="other"
    if fault=="wrong_source":f["id"]="d"*32
    if fault=="wrong_approval":g["approval"]=g["source"]
    if fault=="wrong_revision":f["revision"]=14
    if fault=="already_retried":f["retry_of"]="e"*32
    if fault=="intervening":data.history.insert(0,dict(f,id="f"*32,research={}))
    if fault=="multiple":data.history.append(dict(f,id="f"*32))
    if fault=="changed_xml":data.history[0]["xml_sha256"]=f["xml_sha256"]="a"*64
    if fault=="plan_only":f["plan_only"]=True
    if fault=="unknown":data.history[0]["status"]="UNKNOWN"
    if fault=="unfinished":f["finished_at"]=data.history[0]["finished_at"]=None
    if fault=="past_pick":f["measurements"]={}
    if fault=="mismatched_archive":data.history[0]["error"]="different"
    if fault=="wrong_mode":f["mode"]="simulation"
    if fault=="missing_proof":del f[PROOF]
    if fault=="wrong_status":f["status"]="SUCCEEDED"
    with pytest.raises(ValueError),bridge.scene_scope(g,data.req):
        if fault=="changed_request":
            data.req["research"]["specimen_id"]="other"
            f["research"]["specimen_id"]=data.history[0]["research"]["specimen_id"]="other"
        await bridge._call("start",data.req)
    assert not data.posts


@pytest.mark.asyncio
@pytest.mark.parametrize("field",["retry_approval","retry_of",PROOF,"xml_sha256","plan_only","id"])
@pytest.mark.parametrize("timeout",[None,504])
async def test_reject_changed_acknowledgement_without_reposting(monkeypatch,field,timeout):
    data=case("right")
    install(monkeypatch,data,timeout)
    data.ack[field]=True if field=="plan_only" else "wrong"
    with bridge.scene_scope(data.grant,data.req), pytest.raises(ValueError):
        await bridge._call("start",data.req)
    assert len(data.posts)==1


@pytest.fixture(autouse=True)
def fresh_workcell(monkeypatch):
    """These tests model a working physical cell with a live QM100T."""
    from device_bridges.lerobot import live_platen
    monkeypatch.setattr(live_platen, "observe", lambda provider: {"ready": True})
