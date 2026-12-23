"""Exercise the real ORC/graph handoff without starting any hardware owner."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest

from app.control import design
from app import supplied_handoff
from experiments import removal
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.state import Stage
from tests.unit.test_orchestrator_checkpoint import _planning_boundary_controller
from tests.unit.test_pre_staged_review_binding import reviewed, fleet  # noqa: F401

pytestmark = pytest.mark.usefixtures("handoff_no_external")


async def prepare(fleet, tmp_path, monkeypatch, side="left"):
    fixture = await reviewed(fleet, monkeypatch, side)
    c, calls = _planning_boundary_controller(tmp_path, [])
    c._state, c._run_workcell = fixture._state, fixture._run_workcell
    c._validated_printer_defaults = fixture._validated_printer_defaults
    c._publish_initial_lhs_visualization = AsyncMock()
    state = c._state
    state.stage = Stage.DESIGN
    state.current_experiment_spec = {
        k:state.current_experiment_spec[k] for k in
        ("specimen_id", "candidate_id", "geometry_role", "existing_specimen", "specimen_size_mm")}
    base = deepcopy(state.current_experiment_spec)
    constraints = dict(existing_specimen=True, specimen_size_mm=[50]*3, printer_profile_id="bench")
    meta = state.run_metadata
    meta["planning_cycle_contract"] = dict(total_cycles=1)
    meta["orchestrator_planning_boundary"]["constraints"] = deepcopy(constraints)
    key = "design:reference:1"
    meta["orchestrator_pending_handoff"] = key
    handoff_checkpoint(meta,key,action="prepare",payload=dict(stage="design",next_stage="specimen",
        result_data=dict(ok=True),selected_transition={},transition_candidates=[],guardian_context=None))

    async def complete(task, prompt, **kw):
        request = json.loads(prompt)
        calls.append(request)
        assert request["operation"] == "decide_orchestration"
        return NS(model="controlled", raw={}, text=json.dumps(dict(
            tool="prepare_handoff", arguments=dict(candidate="specimen"),
            reason="Existing specimen verified by approved workcell", evidence_refs=["boundary:result"])))
    c._deps.agent_context.complete = complete
    loops = []
    async def step(ctrl, loop):
        assert ctrl is c
        assert not loops or len(loops)==1, "Unexpected repeated handoff"
        loops.append(loop)
        loop._record_orchestrator_transition = AsyncMock()
        loop._record_orchestrator_followup = AsyncMock()
        loop._emit = AsyncMock()
        loop._run_dir = lambda: tmp_path
        if len(loops) == 1:
            assert loop._supervision_declared
            await loop._resume_completed_handoff(key)
            assert state.stage == Stage.SPECIMEN
        else:
            assert await loop._review_stage_entry(Stage.SPECIMEN)
    monkeypatch.setattr(design, "step_with_scheduled_retries", step)
    await c._run_planning_langgraph_stage(Stage.DESIGN, supplied_constraints=constraints)
    assert state.current_experiment_spec == base
    assert len(calls) == 1
    record = meta["orchestrator_checkpoints"][key]
    assert record["status"] == "consumed" and "supplied_input" in record["payload"]
    state.current_experiment_spec = c._planning_design_spec(base,constraints,1)
    assert removal.authorized(state)
    return NS(c=c, calls=calls, record=record, key=key, meta=meta, state=state, loops=loops, constraints=constraints)


@pytest.mark.parametrize("side", ["left", "right"])
async def test_eligible(fleet,tmp_path,monkeypatch,side):
    case = await prepare(fleet,tmp_path,monkeypatch,side)
    assert supplied_handoff.matches(case.c,case.state,case.record)
    await case.c._run_planning_langgraph_stage(Stage.SPECIMEN)
    assert len(case.calls)==1 and case.meta["orchestrator_stage_entry_key"]==case.key
    assert not fleet.mqtt_client.command
    forecast = case.record["payload"]["supplied_input"]
    assert "removal_review" in forecast["fields"] and "workcell_transfer_review" in forecast["fields"]
    assert case.state.current_experiment_spec["removal_review"] not in json.dumps(forecast)
    assert case.state.current_experiment_spec["removal_review"] not in json.dumps(case.calls)


@pytest.mark.parametrize("change", [
    "task", "goal", "base", "trial", "scale", "removal", "identity", "reply", "owner", "setup", "policy",
    "retry", "review", "arguments", "request", "proof", "scope", "checkpoint", "constraints", "device",
])
async def test_reconsider_changes_before_owner(fleet, tmp_path, monkeypatch, change):
    f = await prepare(fleet, tmp_path, monkeypatch)
    spec = f.state.current_experiment_spec
    packet = f.record["payload"]
    if change == "task":
        spec["mtc_task"]["revision"] += 1
    elif change == "goal":
        f.state.active_goal += " another"
    elif change == "base":
        spec["specimen_size_mm"][0] += 1
    elif change == "trial":
        spec["qm100t_trial"]["parameters"]["speed_mm_min"] = 10
    elif change == "scale":
        spec["cas_scale"]["revision"] += 1
    elif change == "removal":
        spec.pop("removal_review")
    elif change == "identity":
        f.c._run_workcell[1]["removal_identity"]["task_sha256"] = "0"*64
    elif change == "reply":
        f.meta["orchestrator_review_revision"] = 8
    elif change == "owner":
        f.meta["availability_reports"] = {"vision": {"ready":False}}
    elif change == "setup":
        f.meta["experimental_setup_snapshot"]["revision"] = "changed"
    elif change == "policy":
        f.meta["execution_policy"] = {"replaced":True}
    elif change == "retry":
        f.state.retry_counters["specimen"] = 1
    elif change == "review":
        f.meta["orchestrator_planning_boundary"]["workcell_review_id"] = "different"
    elif change == "arguments":
        packet["decision"]["arguments"]["candidate"] = "design"
    elif change == "request":
        packet["authorization_request"]["payload"]["supplied_input"]["fields"].append("altered")
    elif change == "proof":
        packet["decision"]["scope"]["context"]["request_payload"]["sha256"] = "0"*64
    elif change == "scope":
        packet["authorization_scope"]["mode"] = "test"
    elif change == "checkpoint":
        packet["decision"]["scope"]["context"]["checkpoint"] = "old"
    elif change == "constraints":
        f.meta["orchestrator_planning_boundary"]["constraints"]["printer_profile_id"] = "another"
    else:
        spec["experiment_devices"]["utm"] = "other"
    assert not supplied_handoff.matches(f.c,f.state,f.record)
    await f.c._run_planning_langgraph_stage(Stage.SPECIMEN)
    assert len(f.calls)==2 and f.meta["orchestrator_stage_entry_key"].startswith("entry:")
    assert not fleet.mqtt_client.command


@pytest.mark.parametrize("change", ["manual", "multicycle", "actual_print", "stopped", "expired", "pipeline", "failed_builder"])
async def test_projection_is_optional_for_existing_paths(fleet, tmp_path, monkeypatch, change):
    f = await prepare(fleet, tmp_path, monkeypatch)
    f.state.stage = Stage.DESIGN
    f.state.current_experiment_spec = deepcopy(f.record["payload"]["authorization_scope"]["specimen"])
    if change == "manual":
        f.c._run_workcell[1]["pickup_sequence"] = "manual"
    elif change == "multicycle":
        f.meta["planning_cycle_contract"]["total_cycles"] = 2
    elif change == "actual_print":
        f.state.current_experiment_spec.pop("existing_specimen")
    elif change == "stopped":
        f.state.stop_requested = True
    elif change == "expired":
        f.c._run_workcell = (None,None)
    elif change == "pipeline":
        f.meta["specimen_pipeline"] = {"active":True}
    elif change == "failed_builder":
        def unfinished(*args):
            raise ValueError("Original owner handles this")
        monkeypatch.setattr(f.c, "_planning_design_spec", unfinished)
    before = f.state.model_dump(mode="json")
    assert supplied_handoff.propose(f.c, f.state, f.constraints) is None
    assert f.state.model_dump(mode="json") == before and not fleet.mqtt_client.command


async def test_real_printer_stage_revalidates_selection(fleet, tmp_path, monkeypatch):
    from experiments import device_selection
    f = await prepare(fleet, tmp_path, monkeypatch)
    assert supplied_handoff.matches(f.c, f.state, f.record)
    monkeypatch.setattr(device_selection, "selection", lambda root: {"robot":"other"})
    with pytest.raises(ValueError, match="Experiment device selection changed"):
        await f.c._run_planning_specimen_stage(f.state.current_experiment_spec)
    assert len(f.loops)==1 and len(f.calls)==1 and not fleet.mqtt_client.command
