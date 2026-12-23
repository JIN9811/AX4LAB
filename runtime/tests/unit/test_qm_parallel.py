"""The actual graph, clearance session and workcell ledger, with no hardware."""
import asyncio
from types import SimpleNamespace as NS
from copy import deepcopy
import json
import pytest
from agents.equipment.workflow import _scope
from experiments import removal
from experiments.workcell import Workcell
from graphs.schema import load_graph_config
from orchestrator.state import Mode, Stage
from orchestrator.step_receipt import StepReceipt
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.qm_parallel import ParallelRemoval
from tests.unit.test_utm_clear_cycle import state_with_placement, equipment_data
from utils.utm_clear_cycle import current_clear, merge_utm_clear_cycle,scope

def setup(tmp_path):
    state = state_with_placement()
    state.stage, state.mode = Stage.EQUIPMENT, Mode.LIVE
    state.current_experiment_spec.update(experiment_devices=dict(robot=removal.RS,utm="qm"),
            specimen_size_mm=[50]*3,qm100t_trial=dict(test_no="Q",confirmed=True))
    removal.issue(state,dict(task_id=removal.AUTO_TASK,revision=2,target="physical",mode="planning"))
    paths=NS(memory_root=tmp_path/"memory")
    run=tmp_path/state.run_id
    loop=NS(_state=state,_is_current_state=lambda s:s is state,
            _graph_config=load_graph_config("graphs/configs/atr_closed_loop.yaml"))
    receipt=StepReceipt(state,"equipment",paths,run)
    receipt.start()
    join=ParallelRemoval(loop,receipt,dict(decision="allow"))
    evidence=dict(**scope(state),test_no="Q",workflow_id="wf",started=1.,position=531.,
                    approach=642.,physical_contact=True,sample_no="0")
    return state, paths, run, loop, join, evidence

@pytest.mark.asyncio
@pytest.mark.parametrize("order",["reader_first","robot_first","reader_fails"])
async def test_stable_return_dispatches_one_owner_while_csv_pending(tmp_path,order):
    s,paths,run,loop,join,proof=setup(tmp_path)
    m=s.run_metadata
    original=_scope(s)
    calls=[]
    started=asyncio.Event()
    ready=asyncio.Event()
    async def resume(key):
        checkpoint=handoff_checkpoint(m,key,action="consume")
        assert checkpoint["consume_now"] and checkpoint["payload"]["next_stage"]=="manipulation"
        assert not checkpoint["payload"]["mandatory"]
        from orchestrator.handoff_projection import evidence_summary
        summary=evidence_summary({"result_data":checkpoint["payload"]["result_data"]})["result_data"]
        assert summary["platen_return_verified"] and summary["removal_ready"]
        assert summary["ready_for_analysis"] is False and summary["workflow_id"]=="wf"
        assert checkpoint["payload"]["result_data"]["qm_platen_return"]==proof
        m.pop("orchestrator_pending_handoff")
        s.stage=Stage.MANIPULATION
    async def removal_stage(stage):
        assert s.stage==stage==Stage.MANIPULATION
        assert s.run_metadata.get("equipment_result") is None
        receipt=StepReceipt(s,stage.value,paths,run)
        receipt.start()
        assert receipt.ticket["operation"]=="remove"
        calls.append(current_clear(s)["session_id"])
        started.set()
        if order=="reader_first":
            await join.finished.wait()
        current_clear(s).update(state="waiting",success=None)
        ready.set()
        await loop._qm_join.finished.wait()
        receipt.end("completed")
        s.stage=Stage.VISION
    loop._resume_completed_handoff=resume
    loop._execute_agent_stage=removal_stage
    async def equipment(state,ctx):
        assert not started.is_set()
        await ctx.on_qm_platen_returned(proof)
        await ctx.on_qm_platen_returned(proof)
        await asyncio.wait_for(started.wait(),2)
        assert _scope(s.model_copy(update={"stage":Stage.EQUIPMENT}))==original
        assert not join.finished.is_set()
        if order!="reader_first":
            await asyncio.wait_for(ready.wait(),2)
        if order=="reader_fails":
            raise RuntimeError("Data unavailable")
        return equipment_data(s)
    if order=="reader_fails":
        with pytest.raises(RuntimeError,match="Data unavailable"):
            await asyncio.wait_for(join.run(NS(run=equipment),NS()),4)
    else:
        data=await asyncio.wait_for(join.run(NS(run=equipment),NS()),4)
        merge_utm_clear_cycle(s, Stage.EQUIPMENT, data)
    assert join.task.done() and loop._qm_join is None
    assert calls==[current_clear(s)["session_id"]] and current_clear(s)["state"]=="waiting"
    assert m["qm_return_handoff"]["joined_at"]
    log=[json.loads(line) for line in (run/"workcell.jsonl").read_text().splitlines()]
    assert [(v["operation"],v["status"]) for v in log]==[("measure","running"),("measure","completed"),
        ("remove","running"),("remove","completed")]
    assert log[1]["qm_platen_return"]==proof and log[1]["result_review"]=="pending"
    assert Workcell(paths.memory_root).occupied()
    assert "verification_2" not in m["utm_verifications"]

@pytest.mark.asyncio
@pytest.mark.parametrize("reason",["stop","changed","vision","stale","prior","recheck","resume","invalid","unconfirmed","test"])
async def test_no_new_motion_without_live_current_owner(tmp_path,reason):
    s,paths,run,loop,join,proof=setup(tmp_path)
    if reason=="stop":s.stop_requested=True
    if reason=="changed":s.current_experiment_spec["removal"]["revision"]+=1
    if reason=="vision":s.run_metadata["utm_verifications"]["verification_1"]["confirmed"]=False
    if reason=="stale":loop._is_current_state=lambda _:False
    if reason=="prior":s.run_metadata["mtc_clear_execution"]={"robot_run_id":"prior"}
    if reason=="resume":s.run_metadata["equipment_explicit_restart"]=scope(s)
    if reason=="recheck":s.run_metadata["equipment_terminal_review_retry"]="wf"
    if reason=="unconfirmed":s.current_experiment_spec["qm100t_trial"]["confirmed"]=False
    if reason=="test":s.mode=Mode.TEST
    if reason=="invalid":
        with pytest.raises(ValueError,match="measurement"):
            await join(dict(proof,test_no="other"))
    else:
        await join(proof)
    assert join.task is None and not join.receipt.closed and not current_clear(s)

@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["ok","late_error"])
async def test_module_runtime_uses_two_owners_one_removal(tmp_path, handoff_no_external, monkeypatch, outcome):
    from pathlib import Path
    from agents.base_agent import AgentContext, AgentResult
    from agents.registry import AgentRegistry
    from agents.harness.tasks import HarnessCoordinator
    from logging_system.logger_factory import build_logger_bundle
    from orchestrator.run_loop import RunLoop
    from tests.unit.test_langgraph_runtime import _StaticAgent, _StaticStageAgent
    from agents.harness.owner_lifecycle import run_owner_invocation
    from utils.agent_artifact_archive import archive_agent_run
    s,paths,run,_,_,proof = setup(tmp_path / "seed")
    paths.memory_root=tmp_path/"memory"
    paths.runtime_root=Path.cwd()
    paths.run_root=tmp_path/"runs"
    s.run_metadata.pop("workcell",None)
    pool = HarnessCoordinator(2)
    ctx=AgentContext(None,NS(),None,None,None,None,NS(),paths=paths,owner_current_state=lambda:s,
            harness_coordinator=pool, artifact_run_root=str(paths.run_root))
    registry=AgentRegistry()
    registry.register(_StaticAgent("orchestrator_agent",{}))
    bundle=build_logger_bundle(run_id=s.run_id, run_root=paths.run_root, logging_config={})
    events=[]
    calls=[]
    active=asyncio.Event()
    class Owner(_StaticStageAgent):
        @archive_agent_run
        async def run(self, state, ctx):
            owner=state.stage.value
            assert ctx.owner_task_binding(owner) is not None
            return await run_owner_invocation(
                NS(module_id=owner,revision="compiled"),state,ctx,
                lambda check: self.work(state,ctx,check),
                invocation=dict(run_id=state.run_id, loop_index=0,invocation_id="inv-"+owner),
                emit=None)
    class Measure(Owner):
        async def work(self, reader, ctx, check):
            assert reader is not s and ctx.owner_state_is_current(reader)
            branch=ctx.on_qm_platen_returned
            assert ctx.owner_current_state() is reader
            check()
            calls.append("return")
            await branch(proof)
            await asyncio.wait_for(active.wait(),2)
            assert ctx.owner_state_is_current(reader) and branch.reader_valid(reader)
            assert s.stage == Stage.MANIPULATION and reader.stage == Stage.EQUIPMENT
            calls.append("review")
            if outcome=="late_error":
                raise RuntimeError("Missing CSV")
            return AgentResult(success=True, summary="collected", data=equipment_data(reader))
    from agents.manipulation.agent import ManipulationAgent
    from agents.manipulation import decision
    from experiments import device_selection
    async def select(state,ctx,tool,payload,*,task_context):
        assert s is state and ctx.owner_state_is_current(s)
        assert tool=="lerobot.manipulation.start" and payload["task_id"]==removal.AUTO_TASK
        assert payload["source_location"]=="utm_platen" and payload["target_location"]=="discard_bin"
        return dict(status="accepted",scope_valid=True)
    async def device(ctx,tool,payload):
        assert tool=="lerobot.manipulation.start"
        assert "equipment_result" not in s.run_metadata
        assert payload["mtc_task"]==s.current_experiment_spec["removal"]
        calls.append("remove")
        active.set()
        return dict(payload["mtc_task"], status="SUCCEEDED", robot_run_id="removal1",plan_only=False,
            ok=True, research=dict(payload["research"], target="physical"),
            utm_removal=dict(robot_run_id="removal1",arm="left",destination="TR",source="mtc_terminal_disposal"))
    s.current_experiment_spec.update(lerobot_profile_id=removal.RS,
            mtc_task=dict(task_id="transfer",mode="planning",target="physical",revision=1))
    s.run_metadata["specimen_result"]={"specimen_id":"s1"}
    monkeypatch.setattr(device_selection,"selection",lambda root:s.current_experiment_spec["experiment_devices"])
    monkeypatch.setattr(decision,"select_manipulation_tool",select)
    robot=ManipulationAgent()
    monkeypatch.setattr(robot,"_call_tool",device)
    registry.register(Measure("equipment_agent",{}))
    registry.register(robot)
    loop=RunLoop(state=s,agent_registry=registry,orchestrator_agent_name="orchestrator_agent",
            ctx=ctx,logger=bundle.logger,interval_seconds=0,on_event=events.append,
            is_current_state=lambda x:x is s)
    await asyncio.wait_for(loop._execute_agent_stage(Stage.EQUIPMENT),6)
    assert calls==["return","remove","review"], [(k,v.last_result) for k,v in s.agent_status.items() if v.last_result]
    assert s.stage==Stage.VISION
    assert removal.verified(s,current_clear(s))
    assert current_clear(s)["qm_platen_return"]["test_no"]=="Q"
    assert (s.run_metadata["workcell"]["operation"],s.run_metadata["workcell"]["status"])==("remove","waiting")
    assert s.is_paused == (outcome=="late_error")
    assert s.run_metadata["qm_return_handoff"]["result_review"]==("held" if s.is_paused else "complete")

@pytest.mark.asyncio
async def test_cancel_does_not_leave_a_dispatch_waiting_to_run(tmp_path):
    state,_,_,loop,join,proof=setup(tmp_path)
    ready=asyncio.Event()
    async def blocked_review(key):
        ready.set()
        await asyncio.Event().wait()
    loop._resume_completed_handoff=blocked_review
    async def equipment(state,ctx):
        await ctx.on_qm_platen_returned(proof)
        await asyncio.Event().wait()
    invocation=asyncio.create_task(join.run(NS(run=equipment), NS()))
    await asyncio.wait_for(ready.wait(),2)
    invocation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(invocation,2)
    assert join.task.cancelled()
    assert state.run_metadata["qm_return_handoff"]["result_review"]=="cancelled"
