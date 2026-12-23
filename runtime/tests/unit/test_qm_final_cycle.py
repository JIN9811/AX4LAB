"""A supplied specimen ends with its measurement and the normal Guardian review."""
import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agents.bo.agent import BOAgent
from app import qm_analysis
from app.controller import MainController
from orchestrator.state import Mode, OrchestratorState, Stage
from tests.unit.test_bo_agent import _CtxStub


def supplied():
    state = OrchestratorState(run_id="run", experiment_id="exp", stage=Stage.BO, mode=Mode.LIVE,
        current_experiment_spec=dict(existing_specimen=True, geometry_role="reference_only",
            test_type="compression", specimen_id="part", specimen_size_mm=[50]*3, geometry_type="gyroid"))
    state.run_metadata.update(
        planning_cycle_contract=dict(schema="planning_cycle_contract.v1", total_cycles=1, mode="live"),
        orchestrator_design_contract=dict(schema="orchestrator_design_contract.v1", run_id="run",
            status="ready", phase="existing_specimen", geometry_role="reference_only",
            optimization={"status": "not_requested"}, cycle_index=1, total_cycles=1, specimen_size_mm=[50]*3),
        equipment_handoff=dict(validated=True, run_id="run", specimen_id="part", loop_id=0,
            sha256="a"*64, path="/raw.csv"))
    metric = "energy_density_50pct_MJ_per_m3"
    state.latest_analysis = dict(ok=True, quality_gate={"ok_for_bo": True}, objective_score=1.3,
        utm_metrics={metric: 1.3}, source={"fingerprint": {"sha256": "a"*64}, "path": "/raw.csv"},
        bo_handoff=dict(schema_version="analysis_bo_handoff_v2", ok_for_bo=True, run_id="run",
            experiment_id="exp", candidate_id="part", observation_id="run:exp:loop-0:analysis",
            fidelity="utm_high", feasible=True, trust_gate="allow_bo", provenance_refs=["/raw.csv"],
            parameters={"geometry_type": "gyroid"}, objective=dict(metric_name=metric, unit="MJ/m3",
            score=1.3, objective_id="bo-specimen-objective", direction="maximize")))
    return state


async def report(state, tmp_path):
    ctx = _CtxStub()
    ctx.artifact_run_root = tmp_path
    return await BOAgent()._run_task(state, ctx)


async def test_report_measured_value_without_assigning_nominal_coordinates(tmp_path, monkeypatch):
    import agents.bo.final_report as final
    monkeypatch.setattr(final, "propose_next", Mock(side_effect=AssertionError("unexpected fit")))
    s = supplied()
    result = await report(s, tmp_path)
    assert result.success, result.summary
    data = result.data["bo_result"]
    assert data["optimization_phase"] == "final_report" and data["budget"] == 1
    assert data["best_observation"]["score"] == 1.3 and data["best_observation"]["unit"] == "MJ/m3"
    assert data["observation_integrity"]["accepted_count"] == 1
    assert not data["best_observation"]["parameters"] and not data["parameter_space"]
    assert not data["model"] and not data["next_design_request"] and not data["recommendation"]
    text = MainController._format_planning_bo_message(object.__new__(MainController), result.data)
    assert "1.3" in text and "MJ/m3" in text and "GP 관측 수" not in text


@pytest.mark.parametrize("field,value", [
    ("candidate_id", "other"), ("experiment_id", "other"), ("ok_for_bo", False),
    ("fidelity", "synthetic"), ("trust_gate", "block"), ("feasible", False),
    ("objective_hash", "unrelated"), ("provenance_refs", []), ("run_id", "other"),
    ("objective.objective_id", "other"), ("objective.metric_name", "other"), ("objective.score", 9), ("objective.score", True),
])
async def test_supplied_result_rejects_invalid_evidence(tmp_path, field, value):
    s = supplied()
    data = s.latest_analysis["bo_handoff"]
    if "." in field:
        parent, field = field.split(".")
        data = data[parent]
    data[field] = value
    assert not (await report(s, tmp_path)).success


@pytest.mark.parametrize("field,value", [
    ("equipment_handoff.sha256", "b"*64), ("orchestrator_design_contract.run_id", "other"),
    ("orchestrator_design_contract.optimization", {"status": "requested"}),
    ("planning_cycle_contract.total_cycles", 2)])
async def test_never_turn_a_mismatched_contract_into_a_report(tmp_path, field, value):
    s = supplied()
    section, key = field.split(".")
    s.run_metadata[section][key] = value
    assert not (await report(s, tmp_path)).success


@dataclass
class Context:
    tools: object


@pytest.mark.parametrize("stage", [Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO])
@pytest.mark.parametrize("outcome", ["continue", "pending_guardian_review", "error", "exception"])
async def test_final_resume_obeys_graph_terminal_and_real_holds(stage, outcome, tmp_path, monkeypatch):
    from app import qm_analysis_quality
    monkeypatch.setattr(qm_analysis_quality, "prepare", lambda *_: None)
    s = supplied()
    s.stage, s.is_paused = stage, True
    original = Context(Mock())
    pending = []
    async def tail(spec, **kwargs):
        assert not any(v for k, v in kwargs.items() if k.startswith("pause_after"))
        assert kwargs["resume_stage"] == stage and kwargs["cycle_index"] == kwargs["total_cycles"] == 1
        tools = c._deps.agent_context.tools
        with pytest.raises(ValueError):
            tools.call("printer.prepare", {})
        tools.call("device.health", {})
        original.tools.call.assert_called_once_with("device.health", {})
        if outcome == "exception":
            raise RuntimeError("incomplete")
        if outcome == "continue":
            s.stage, s.loop_count = Stage.COMPLETE, 1
        elif outcome == "error":
            s.stage = Stage.ERROR
        else:
            s.is_paused, s.stage = True, Stage.GUARDIAN
        return dict(ok=outcome != "error", decision=outcome)
    c = SimpleNamespace(_state=s, _deps=SimpleNamespace(run_root=tmp_path, agent_context=original),
        _error_resume_lock=asyncio.Lock(), _planning_request_lock=asyncio.Lock(),
        _planning_cycle_limit=lambda spec: 1, _planning_handoff_active=lambda: False,
        _plc_service_start_rejection=AsyncMock(return_value=None), _active_safety_sources=lambda: [],
        snapshot=lambda: {"is_running": False}, _is_planning_test_spec=lambda spec: False,
        _run_planning_loop_tail=tail, _emit_control_event=AsyncMock(), _set_planning_handoff_task=pending.append)
    response = await qm_analysis.resume_postprocessing(c, stage, lambda *_: (s.model_copy(deep=True), {}))
    assert response["ok"]
    await pending[0]
    assert c._deps.agent_context is original
    receipt = s.run_metadata["qm_" + stage.value]
    if outcome == "exception":
        assert "incomplete" in receipt["error"]
    else:
        assert receipt["decision"] == outcome, receipt
    assert s.is_paused == (outcome != "continue")
