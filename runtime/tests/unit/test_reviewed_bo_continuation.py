from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.bo.agent import BOAgent
from orchestrator.approval_binding import fingerprint
from orchestrator import setup_design_space
from tests.unit.test_design_controller_inputs import controller


def approved_domain():
    space = deepcopy(BOAgent.DEFAULT_PARAMETER_SPACE)
    space.update(cell_size_mm=[6.0, 9.0], wall_thickness_mm=[0.6, 0.9], tpms_thickness=[0.0])
    return space


def state_for(space, run_id='test-run'):
    binding = {'run_id':run_id, 'session_id':'fixture', 'revisions':{'scope':1}, 'space_sha256':fingerprint(space)}
    return SimpleNamespace(run_id=run_id, run_metadata={
        'orchestrator_planning_boundary': {'bo_setup_binding':deepcopy(binding)},
        'orchestrator_design_contract': {'bo_setup_binding':deepcopy(binding),'parameter_space':deepcopy(space)}},
        current_experiment_spec={'tpms_thickness':0.4948534821341618})


def test_bound_bo_preserves_fixed_control_after_geometry_realization():
    space = approved_domain()
    state = state_for(space)
    assert BOAgent._fixed_surface_space_for_state(space,state) == space
    assert state.current_experiment_spec['tpms_thickness'] == 0.4948534821341618
    state.run_metadata.clear()
    assert BOAgent._fixed_surface_space_for_state(space,state)['tpms_thickness'] == [0.4948534821341618]


@pytest.mark.parametrize("completed", [0, 1])
def test_fully_fixed_review_replicates_only_its_single_point(tmp_path, monkeypatch, completed):
    c = controller(tmp_path)
    space = approved_domain()
    space.update(cell_size_mm=[7.0], wall_thickness_mm=[0.8])
    state = state_for(space, c._state.run_id)
    c._state.run_metadata.update(state.run_metadata, bo_settings={"parameter_space":space},
        specimen_pipeline={"limit":2, "completed":completed, "items":[
            dict(status="accepted" if completed else "printing", parameters={k:v[0] for k,v in space.items()})]})
    bind = state.run_metadata['orchestrator_planning_boundary']['bo_setup_binding']
    monkeypatch.setattr(setup_design_space, 'approved_bo_space', lambda *a, **k: (space, bind))
    result = c._publish_orchestrator_design_contract({"geometry_type":"gyroid"}, cycle_index=2, total_cycles=2)
    assert (result["cell_size_mm"], result["wall_thickness_mm"]) == (7, .8)
    assert c._state.run_metadata["orchestrator_design_contract"]["phase"] == "fixed_replicate"


@pytest.mark.parametrize('change',['scope','run','config','design','missing'])
def test_stale_or_damaged_binding_cannot_rewrite_the_bo_domain(change):
    space = approved_domain()
    state = state_for(space)
    contract = state.run_metadata['orchestrator_design_contract']
    if change=='scope': contract['bo_setup_binding']['revisions']['scope'] += 1
    if change=='run': state.run_id = 'other'
    if change=='config': space['top_cap_enabled'] = [True]
    if change=='design': contract['parameter_space']['tpms_thickness'] = [.49]
    if change=='missing': del contract['bo_setup_binding']
    with pytest.raises(ValueError,match='BO Setup'):
        BOAgent._fixed_surface_space_for_state(space,state)


@pytest.mark.parametrize('request_record',[None, {'status':'blocked','constraints':{}}])
def test_later_reviewed_design_cannot_reseed_without_an_accepted_bo_request(tmp_path,monkeypatch,request_record):
    c = controller(tmp_path)
    space = approved_domain()
    state = state_for(space,c._state.run_id)
    c._state.run_metadata.update(state.run_metadata)
    c._state.run_metadata['bo_settings'] = {'parameter_space':deepcopy(space)}
    if request_record is not None:
        c._state.run_metadata['next_design_request'] = request_record
    bind = state.run_metadata['orchestrator_planning_boundary']['bo_setup_binding']
    monkeypatch.setattr(setup_design_space, 'approved_bo_space', lambda *a, **k: (space,bind))
    monkeypatch.setattr(BOAgent, 'initial_design_request', lambda *a, **k: pytest.fail('Later cycle reseeded'))
    with pytest.raises(ValueError, match='next candidate'):
        c._publish_orchestrator_design_contract({'geometry_type':'gyroid'},cycle_index=2,total_cycles=15)
    assert c._state.run_metadata['orchestrator_design_contract']==state.run_metadata['orchestrator_design_contract']


def test_rejected_analysis_clears_old_recommendation_and_cannot_reopen_design(tmp_path, monkeypatch):
    import asyncio
    from orchestrator.state import Mode, Stage
    from tests.unit.test_bo_agent import _CtxStub

    c = controller(tmp_path)
    state = c._state
    state.mode, state.stage = Mode.TEST, Stage.BO
    space = approved_domain()
    state.run_metadata.update(state_for(space, state.run_id).run_metadata)
    state.run_metadata['bo_settings'] = {'parameter_space':deepcopy(space)}
    state.run_metadata['next_design_request'] = {'status':'ready','constraints':{'cell_size_mm':7.2}}
    state.current_experiment_objective = {'metric_name':'energy_density_50pct_MJ_per_m3','direction':'maximize'}
    state.latest_analysis = {'bo_observation':{'schema':'bo_observation.v1','status':'blocked','ok_for_bo':False,
                                'candidate_id':'no-score','parameters':{'cell_size_mm':7.2,'wall_thickness_mm':0.68},
                                'metric_name':'energy_density_50pct_MJ_per_m3','objective_score':None}}
    ctx = _CtxStub()
    original = deepcopy(state.run_metadata['orchestrator_design_contract'])
    result = asyncio.run(BOAgent().run(state,ctx))
    assert not result.success and result.data['bo_result']['failure_code']=='BO_EXACT_OBJECTIVE_OBSERVATION_REQUIRED'
    assert 'next_design_request' not in state.run_metadata
    bind = original['bo_setup_binding']
    monkeypatch.setattr(setup_design_space, 'approved_bo_space', lambda *a, **kw: (space,bind))
    with pytest.raises(ValueError,match='next candidate'):
        c._publish_orchestrator_design_contract({'geometry_type':'gyroid'},cycle_index=2,total_cycles=15)
    assert state.run_metadata['orchestrator_design_contract']==original
