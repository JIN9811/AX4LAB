from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentResult
from agents.equipment.qm100t_cycle import ORDER, PROFILE, flow_digest
from device_bridges.lab_equipment.contract import RunRequest
from orchestrator.state import OrchestratorState


@pytest.mark.asyncio
@pytest.mark.parametrize('profile', [PROFILE, 'utm_windows_v1'])
async def test_common_run_reaches_canonical_agent_and_preserves_device_inputs(monkeypatch, tmp_path, profile):
    from app import main
    monkeypatch.setattr(main, 'RUNTIME_PATHS', replace(main.RUNTIME_PATHS, memory_root=tmp_path / 'workspace'))
    parent = OrchestratorState(run_id='parent', experiment_id='E-parent')
    captured = []
    async def emit(**kwargs): pass
    async def run(self, state, ctx, flow, **kwargs):
        captured.append(deepcopy(state))
        return AgentResult(success=False, summary='controlled interruption', data={})
    flow = {'profile_id': profile, 'blocks': [
        {'id': key, 'skill': {'skill_id': key, 'skill_version': '0.5.0'}}
        for key in (ORDER if profile == PROFILE else ['existing_shimadzu_skill'])]}
    digest = flow_digest(flow)
    monkeypatch.setattr(main, 'controller', SimpleNamespace(_state=parent,
        _deps=SimpleNamespace(agent_context=None), emit_workspace_result=emit))
    registered = SimpleNamespace(profile_id=profile, equipment_module=(
        'qm100t' if profile == PROFILE else 'shimadzu_trapezium'))
    monkeypatch.setattr(main, '_equipment_profile_registry', lambda: SimpleNamespace(get=lambda _: registered))
    monkeypatch.setattr(main, '_equipment_skill_flow_store', lambda: SimpleNamespace(get=lambda _: flow))
    monkeypatch.setattr(main, '_equipment_skill_flow_payload', lambda _: {
        'flow': flow, 'flow_digest': digest, 'readiness': {'ready': True}})
    monkeypatch.setattr(main, '_reset_equipment_agentic_progress', lambda _: True)
    monkeypatch.setattr(main.LabEquipmentAgent, '_run_equipment_skill_flow', run)
    monkeypatch.setattr(main._LAB_EQUIPMENT_BRIDGE, 'root', tmp_path)
    parameters = {'x_mm': 30., 'y_mm': 40., 'z_mm': 45., 'end_displacement_mm': 15.,
                  'speed_mm_min': 30., 'load_range_kgf': 5000} if profile == PROFILE else {}
    response = await main._LAB_EQUIPMENT_BRIDGE.run(profile,
        RunRequest(confirm_execute=True, flow_digest=digest, parameters=parameters))
    assert response['module_id'] == ('qm100t' if profile == PROFILE else 'shimadzu_trapezium')
    assert len(captured) == 1
    spec = captured[0].current_experiment_spec
    assert spec['equipment_profile_id'] == profile
    assert spec['equipment_agentic_confirm_execute'] is True
    if profile == PROFILE:
        assert spec['qm100t_trial']['parameters'] == parameters
        assert captured[0].experiment_id != 'E-parent'
    else:
        assert 'qm100t_trial' not in spec
    assert parent.experiment_id == 'E-parent'
    assert profile not in main._EQUIPMENT_AGENTIC_ACTIVE_PROFILES


@pytest.mark.asyncio
async def test_editing_branches_during_an_active_trial_is_rejected_before_saving(monkeypatch):
    from app import main
    from fastapi import HTTPException
    monkeypatch.setattr(main, '_EQUIPMENT_AGENTIC_ACTIVE_PROFILES', {PROFILE})
    monkeypatch.setattr(main, '_equipment_profile_registry',
                        lambda: pytest.fail('An active trial must be rejected before flow edits'))
    with pytest.raises(HTTPException) as error:
        await main.put_equipment_profile_skill_flow(PROFILE, main.EquipmentSkillFlowSaveRequest(flow={}))
    assert error.value.status_code == 409
