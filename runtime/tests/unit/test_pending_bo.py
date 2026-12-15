from types import SimpleNamespace as NS
import pytest
from orchestrator.state import OrchestratorState, Mode
from agents.bo.agent import BOAgent
from app import workcell_review as wc


def test_pending_lhs_is_not_a_measurement_or_proposed_twice():
    state = OrchestratorState(mode=Mode.LIVE,run_id="r",experiment_id="e")
    a = BOAgent.initial_design_request(state, initial_design_size=4)
    state.run_metadata["specimen_pipeline"] = {"items":[dict(status="printing", parameters=a["constraints"])]}
    b = BOAgent.initial_design_request(state, initial_design_size=4)
    assert b["index"] == 2 and b["constraints"] != a["constraints"]
    assert b["points"][0]["status"] == "pending"
    assert not state.experiment_evaluations


def test_last_warmup_point_pending_does_not_fit_gp_to_one_measurement(monkeypatch):
    from experiments import benchmark
    from experiments.benchmark import BOParameterSpace
    space = BOParameterSpace.from_mapping(BOAgent.DEFAULT_PARAMETER_SPACE)
    a, b = space.lhs_points(2, seed=7)
    monkeypatch.setattr(benchmark, "propose_botorch_next", lambda **kw: pytest.fail("premature GP"))
    result = benchmark._run_botorch_strategy(
        payload=dict(pending_designs=[a], prior_evaluations=[dict(parameters=b,score=1.)],
                     initial_design_size=2, sequential_only=True),
        parameter_space=BOAgent.DEFAULT_PARAMETER_SPACE, base_request={}, budget=3, seed=7,
        acquisition="ei", kappa=2., evaluator=None)
    assert result["ok"] and result["initial_design"]["completed"] == 1
    assert space.signature(result["results"][0]["parameters"]) not in {space.signature(a),space.signature(b)}


@pytest.mark.asyncio
async def test_orc_proposes_capacity_without_approval(monkeypatch):
    async def preview(owner, pending_id):
        return dict(revision="a"*64,issues=[],size=[50]*3,cas_scale={"session_id":"private-value"},
            routes=[{"station":"left"},{"station":"right"}],removal={"revision":7})
    monkeypatch.setattr(wc,"preview",preview)
    async def complete(*,prompt):
        assert "private-value" not in prompt and "compression" in prompt
        return NS(text='{"parallel_printers":2,"first_station":"right"}'), "ok"
    owner=NS(_complete_live_planning_prompt=complete,_state=NS(active_goal="compression"))
    args=wc.Proposal(pending_id="p",revision="a"*64,specimens=4)
    result=await wc.propose(owner,args)
    assert result["parallel_printers"]==2 and result["first_station"]=="right"
    assert not hasattr(owner,"_workcell_review")
    args.specimens=1
    with pytest.raises(ValueError):
        await wc.propose(owner,args)
