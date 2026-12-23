from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentResult
from agents.equipment.qm100t_cycle import ORDER, PROFILE, flow_digest
from orchestrator.state import OrchestratorState


@pytest.mark.asyncio
async def test_every_new_qm_agentic_run_gets_a_new_number_and_preserves_parent(monkeypatch, tmp_path):
    from dataclasses import replace
    from app import main
    monkeypatch.setattr(main, 'RUNTIME_PATHS', replace(main.RUNTIME_PATHS, memory_root=tmp_path / 'memory'))
    state = OrchestratorState(run_id='parent-run', experiment_id='E-parent')
    state.current_experiment_spec = {'specimen_id': 'old-specimen', 'other': 'preserved'}
    original = deepcopy(state)
    captured = []
    async def emit(**kwargs): pass
    async def run(self, state, ctx, flow, **kwargs):
        captured.append(deepcopy(state))
        return AgentResult(success=False, summary='fixture interrupted before dispatch', data={'not_dispatched': True})
    flow = {'profile_id': PROFILE, 'blocks': [
        {'id': key, 'skill': {'skill_id': key, 'skill_version': '0.5.0'}} for key in ORDER]}
    monkeypatch.setattr(main, 'controller', SimpleNamespace(_state=state,
        _deps=SimpleNamespace(agent_context=None), emit_workspace_result=emit))
    profile = SimpleNamespace(profile_id=PROFILE, equipment_module='qm100t')
    monkeypatch.setattr(main, '_equipment_profile_registry', lambda: SimpleNamespace(get=lambda _: profile))
    monkeypatch.setattr(main, '_equipment_skill_flow_store', lambda: SimpleNamespace(get=lambda _: flow))
    monkeypatch.setattr(main, '_reset_equipment_agentic_progress', lambda _: True)
    monkeypatch.setattr(main.LabEquipmentAgent, '_run_equipment_skill_flow', run)
    request = main.EquipmentAgenticRunRequest(confirm_execute=True, flow_digest=flow_digest(flow),
        qm100t_trial={'x_mm': 50., 'y_mm': 50., 'z_mm': 50., 'end_displacement_mm': 35.,
                     'speed_mm_min': 50., 'load_range_kgf': 2000})
    for _ in range(3):
        await main.post_equipment_profile_agentic_run(PROFILE, request)
    numbers = [s.current_experiment_spec['qm100t_trial']['test_no'] for s in captured]
    assert len(set(numbers)) == 3
    assert 'E-parent' not in numbers
    for s, number in zip(captured, numbers):
        assert s.experiment_id == s.current_experiment_spec['specimen_id'] == number
        assert s.current_experiment_spec['other'] == 'preserved'
        assert s.run_id == original.run_id
    assert state == original
