"""Offline QM flow tests. No tool call, worker, or sensor is needed."""
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentResult
from agents.equipment import qm100t_cycle as qm, qm_collection_resume
from agents.equipment.agent import LabEquipmentAgent
from orchestrator.state import Mode
from utils.equipment_skill_runtime import canonical_sha256


def _package(key):
    name = key + "_0_5_0_segment_001"
    return dict(manifest=dict(enabled=True, lifecycle="deployed", target_profile="qm",
                              deployment=dict(bridge_id="worker")),
                workflow={"program_ids": [name]},
                programs=[dict(program_id=name, sequence=[
                    dict(action="assert_exact_field", target="identity_test_no", expected_text="{test_no}", required=True),
                    dict(action="assert_exact_field", target="identity_sample_no", expected_text="{sample_no}", required=True),
                    dict(action="screenshot", required=True)])])


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "normal", "absent", "callback_error", "wrong_tail", "missing_tail", "no_contact", "no_proof",
    "not_higher", "pending", "restart", "retry", "resumed", "failed_return", "blocked_return",
])
async def test_preset_two_handoff(tmp_path, monkeypatch, case):
    flow = dict(profile_id="qm", flow_id="trial", blocks=[
        dict(id=k, skill=dict(skill_id=k, skill_version="0.5.0"),
             agentic=dict(completed="next", failed="__blocked__"), vision=dict(enabled=False)) for k in qm.ORDER])
    flow["blocks"][7]["branches"] = [dict(condition="qm_no_contact", target=qm.ORDER[9], enabled=True)]
    flow["blocks"][10]["branches"] = [dict(condition="qm_no_contact", target="__stopped__", enabled=True)]
    if case == "blocked_return":
        flow["blocks"][10]["agentic"]["completed"] = "__blocked__"
    spec = dict(specimen_id="S", qm100t_trial=dict(test_no="T", confirmed=True, flow_digest=qm.flow_digest(flow),
        parameters=dict(x_mm=50., y_mm=50., z_mm=50., speed_mm_min=50., end_displacement_mm=35., load_range_kgf=2000)))
    state = SimpleNamespace(run_id="R", loop_count=7, mode=Mode.LIVE, current_experiment_spec=spec, run_metadata={})
    checkpoint = {"workflow_execution_id": "wf"}
    if case == "restart":
        state.run_metadata["equipment_explicit_restart"] = dict(run_id="R", loop_id=7, specimen_id="S")
    elif case == "retry":
        spec["qm100t_retry"] = {"execution_id": "previous"}
    elif case == "resumed":
        checkpoint.update(next_index=1)
    calls = []
    async def callback(evidence):
        assert checkpoint["next_index"] == 11
        assert list(calls) == list(qm.ORDER[:11])
        assert evidence == dict(run_id="R", loop_id=7, specimen_id="S", test_no="T", sample_no="0",
                                workflow_id="wf", position=531., approach=642., started=800., physical_contact=True)
        calls.append("callback")
        if case == "callback_error":
            raise ValueError("handoff failed")

    def package(path):
        key = path.parent.name
        result = _package(key)
        if key == qm.ORDER[-1]:
            if case == "wrong_tail":
                result["programs"][0]["sequence"][-1]["action"] = "click"
            if case == "missing_tail":
                raise FileNotFoundError(key)
        return result

    async def simulate(cycle, agent, ctx, request):
        key = request["skill_id"]
        calls.append(key)
        if case == "no_contact" and key == qm.ORDER[7]:
            error = qm.QMInterlock("QM_SPECIMEN_NO_CONTACT", "no contact")
            error.recovery = {"no_contact_return_allowed": True}
            raise error
        if key == qm.ORDER[10]:
            if case == "failed_return":
                raise ValueError("return failed")
            cycle.started, cycle.approach = 800., 642.
            cycle.returned_position = 642. if case == "not_higher" else 531.
            cycle.contact_confirmed = case != "no_proof"
            cycle.motion_pending = case == "pending"
            cycle.completed = list(qm.ORDER[:11])
        if case == "normal" and key in qm.ORDER[11:]:
            assert request["_qm_tail_sha256"] == canonical_sha256(_package(key)["programs"][0])
        return AgentResult(success=True, summary="step completed")

    agent = LabEquipmentAgent()
    tools = SimpleNamespace(resource=lambda name: (lambda request: lambda: None)
                            if name == "equipment.qm100t_measurement_reader" else None)
    ctx = SimpleNamespace(paths=SimpleNamespace(memory_root=tmp_path), tools=tools)
    if case != "absent":
        ctx.on_qm_platen_returned = callback
    monkeypatch.setattr(qm_collection_resume, "validate_skill_package", package)
    monkeypatch.setattr(qm.Cycle, "run", simulate)
    monkeypatch.setattr(agent, "_run_execution_settings", lambda *args: {"execution_mode": "skill_flow"})
    monkeypatch.setattr(agent, "_base_run_payload", lambda state: {"source_stage_context": {}})
    monkeypatch.setattr(agent, "_write_skill_flow_execution", lambda *a, **kw: None)
    monkeypatch.setattr(agent, "_preflight_skill_flow_resources",
                        lambda **kw: dict(ok=True, equipment_module="qm100t", bridge_id="worker"))
    run = agent._run_equipment_skill_flow(state, ctx, flow, checkpoint=checkpoint)
    if case == "callback_error":
        with pytest.raises(ValueError, match="handoff failed"):
            await run
        assert calls[-1] == "callback"
        return
    result = await run
    assert calls.count("callback") == (1 if case == "normal" else 0)
    if case in {"no_contact", "failed_return", "blocked_return"}:
        assert not result.success and calls[-1] == qm.ORDER[10]
    else:
        assert result.success and calls[-2:] == list(qm.ORDER[-2:])


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["click", "other_id", "computer_use", "extra_program"])
async def test_changing_result_program_after_handoff_cannot_dispatch(tmp_path, monkeypatch, change):
    from agents.equipment import agent as module
    key = qm.ORDER[11]
    package = _package(key)
    digest = canonical_sha256(package["programs"][0])
    if change == "click":
        package["programs"][0]["sequence"][-1]["action"] = "click"
    elif change == "other_id":
        package["workflow"]["program_ids"] = ["qm100t_start_0_5_0_segment_001"]
    elif change == "extra_program":
        package["programs"].append(_package(qm.ORDER[6])["programs"][0])

    agent = LabEquipmentAgent()
    settings = {"execution_mode": "computer_use" if change == "computer_use" else "skill_flow"}
    registry = SimpleNamespace(get=lambda *a: package, freeze_execution_settings=lambda **kw: settings,
                               begin_execution=lambda **kw: pytest.fail("unexpected dispatch"))
    profiles = SimpleNamespace(get=lambda target: object())
    monkeypatch.setattr(module, "EquipmentSkillRegistry", lambda root: registry)
    monkeypatch.setattr(module.EquipmentProfileRegistry, "default", lambda **kw: profiles)
    monkeypatch.setattr(agent, "_run_execution_settings", lambda *args: settings)
    state = SimpleNamespace(run_id="R")
    ctx = SimpleNamespace(paths=SimpleNamespace(memory_root=tmp_path))
    request = dict(skill_id=key, version=qm.VERSION, target_profile="qm", _qm_worker="worker",
                   _execution_settings=settings, _computer_use_model_selection={"name": "test"},
                   _qm_tail_sha256=digest)
    result = await agent._run_equipment_skill(state, ctx, request)
    assert not result.success
    assert result.data["equipment_handoff"]["message"] == "QM result program changed after platen return"
