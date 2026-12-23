"""Repeated empty observations require a new attestation and approval at each boundary."""
from copy import deepcopy
import pytest

from app import observation_history as chain, saved_runs as runs
from device_bridges.lerobot import saved_runs as bridge
from tests.unit.test_observation_return_bridge import case, install, PROOF

pytestmark = pytest.mark.usefixtures("handoff_no_external")


def repeated(depth):
    data = case("left")
    proof = data.grant[PROOF]
    history = []
    for i in range(depth):
        current = data.history[0]
        approval = f"{100+i:032x}"
        history.append(dict(source=current["id"], approval=approval, observation_return_proof=proof))
        child = dict(current, id=f"{200+i:032x}", retry_of=current["id"], retry_approval=approval,
                     observation_return_proof=proof, started_at=f"start-{i}", finished_at=f"end-{i}")
        data.history.insert(0,child)
        proof = f"{300+i:064x}"
    data.failed = dict(deepcopy(child), observation_retry_proof=proof)
    data.grant.update(source=child["id"], observation_return_proof=proof, observation_history=history)
    data.ack.update(retry_of=child["id"], observation_return_proof=proof)
    return data


@pytest.mark.parametrize("depth", [1, 2, 4])
@pytest.mark.parametrize("timeout", [None,504])
async def test_issue_only_new_attestation_once(monkeypatch, depth, timeout):
    data = repeated(depth)
    install(monkeypatch,data,timeout)
    monkeypatch.setattr("device_bridges.lerobot.live_platen.observe", lambda provider: {"ready": True})
    with bridge.scene_scope(data.grant, data.req):
        response=await bridge._call("start",data.req)
        with pytest.raises(ValueError):
            await bridge._call("start",data.req)
    assert response["retry_of"] == data.failed["id"]
    assert len(data.posts)==1
    assert data.posts[0]["scene_retry"]=={k:v for k,v in data.grant.items() if k!="observation_history"}
    assert response[PROOF] == data.failed["observation_retry_proof"] != data.failed[PROOF]


@pytest.mark.parametrize("corrupt", ["intervening","latest","claim","proof","source","different_xml",
    "ended","unknown","measurement","missing","unrelated","approval","parent","task","prior_claim","no_history",
    "latest_unverified","active","hold","missing_parent","fresh_proof","child_owner","different_trial"])
async def test_incomplete_or_changed_chain_cannot_dispatch(monkeypatch,corrupt):
    data=repeated(2)
    history=data.grant["observation_history"]
    if corrupt=="intervening":
        data.history.insert(1,dict(data.history[0],id="3"*32,research={}))
    elif corrupt=="latest":data.history.insert(0,dict(data.history[0],id="3"*32,research={}))
    elif corrupt=="claim":data.grant["approval"]=history[0]["approval"]
    elif corrupt=="proof":data.grant[PROOF]=data.failed["observation_retry_proof"]=history[1][PROOF]
    elif corrupt=="source":data.grant["source"]=history[0]["source"]
    elif corrupt=="different_xml":data.history[-1]["xml_sha256"]="bad"
    elif corrupt=="ended":data.history[1]["finished_at"]=None
    elif corrupt=="unknown":data.history[-1]["status"]="UNKNOWN"
    elif corrupt=="measurement":data.history[1]["measurements"]={}
    elif corrupt=="missing":del data.failed["observation_retry_proof"]
    elif corrupt=="unrelated":data.history[-1]["task_id"]="unrelated"
    elif corrupt=="approval":data.history[1]["retry_approval"]="f"*32
    elif corrupt=="parent":data.history[-1]["retry_of"]="a"*32
    elif corrupt=="task":data.history[-1]["revision"]+=1
    elif corrupt=="prior_claim":history[0]["approval"]="3"*32
    elif corrupt=="no_history":del data.grant["observation_history"]
    elif corrupt=="latest_unverified":data.failed["attachment"]="load"
    elif corrupt=="active":data.state["active_run"]={"id":"other"}
    elif corrupt=="hold":data.state["backend"]["execution_recovery"]["home_hold"]=False
    elif corrupt=="missing_parent":data.history.pop()
    elif corrupt=="fresh_proof":data.failed["observation_retry_proof"]="d"*64
    elif corrupt=="child_owner":data.history[0]["retry_of"]="d"*32
    elif corrupt=="different_trial":data.history[1]["research"]={"run_id":"another"}
    install(monkeypatch,data)
    monkeypatch.setattr("device_bridges.lerobot.live_platen.observe", lambda provider: {"ready": True})
    with bridge.scene_scope(data.grant,data.req),pytest.raises(ValueError):
        await bridge._call("start",data.req)
    assert not data.posts


def test_checkpoint_selection_never_reuses_a_claim(tmp_path):
    folder=tmp_path/"run/recovery"
    folder.mkdir(parents=True)
    def make(stem):
        path=folder/(stem+".json")
        path.write_text("{}")
        path.chmod(0o600)
        return path
    old=make("return_review")
    assert runs.selection(tmp_path,"run")==old
    old.with_suffix(".claim").write_text("consumed")
    with pytest.raises(ValueError): runs.selection(tmp_path,"run")
    second=make(chain.stem("a"*32,True))
    assert runs.selection(tmp_path,"run")==second
    assert runs.checkpoint_kind(second)=="return_review"
    third=make(chain.stem("b"*32,True))
    with pytest.raises(ValueError):runs.selection(tmp_path,"run")
    second.with_suffix(".claim").write_text("consumed")
    assert runs.selection(tmp_path,"run")==third
    third.with_suffix(".claim").write_text("consumed")
    with pytest.raises(ValueError):runs.selection(tmp_path,"run")

@pytest.mark.parametrize("mismatch",["none","different_owner","other_gate","unmatched_step","missing_post"])
async def test_equipment_boundary_rechecks_exact_step_history_and_all_holds(monkeypatch,tmp_path,mismatch):
    import json
    from tests.unit.test_transfer_recheck import continued
    from app import transfer_recheck as tr
    c=continued(tmp_path)
    s=c._state
    run=tmp_path/"trial"
    m=s.run_metadata
    review=m["scene_retry"]
    # The original single-failure packet is verified independently. This test
    # isolates the subsequent workcell and Guardian accounting for two attempts.
    assert tr._original(s,run,review)["gate_id"]=="old"
    first=deepcopy(m["guardian_gates"][0])
    first.update(gate_id="earlier",created_at="2019")
    m["guardian_gates"].insert(0,first)
    if mismatch=="other_gate":
        other=deepcopy(first)
        other["gate_id"]="unrelated"
        m["guardian_gates"].insert(0,other)
    m["guardian_recovery_wait"]["graph_gate_pressure"]=tr.GuardianAgent._resolve_graph_gate_pressure(s)
    review["observation_history"]=[dict(step="earlier-step",session="earlier-session",failed_gate_id="earlier")]
    owner,identity=tr._identity(s)
    with tr.Workcell(tmp_path).transaction() as db:
        db.execute("INSERT INTO cell_steps(rowid,id,owner,operation,status,session,ended) "
                   "VALUES(-1,'earlier-step',?,'transfer','superseded',?,CURRENT_TIMESTAMP)",
                   ("different" if mismatch=="different_owner" else owner,"earlier-session"))
    file=run/"workcell.jsonl"
    prefix="".join(json.dumps(dict(identity,id="earlier-step",operation="transfer",
        status=status,resources=["utm_platen"]))+"\n" for status in ("running","unknown"))
    if mismatch!="unmatched_step":
        file.write_text(prefix+file.read_text())
    if mismatch=="missing_post":
        m["guardian_gates"][-1]["ok_for_next_stage"]=False
    monkeypatch.setattr(tr,"_original",lambda state,run,review:next(
        g for g in state.run_metadata["guardian_gates"] if g["gate_id"]==review["failed_gate_id"]))
    if mismatch!="none":
        with pytest.raises(ValueError):
            await tr.before_equipment(c)
        assert all(g["audit_log"].get("lifecycle")!="resolved" for g in m["guardian_gates"])
        assert review["status"]=="submitted"
        return
    await tr.before_equipment(c)
    await tr.before_equipment(c)
    assert [g["gate_id"] for g in m["guardian_gates"] if g["audit_log"].get("lifecycle")=="resolved"] == ["earlier","old"]
    assert review["status"]=="verified"
