"""Only a matching held equipment entry can request a placement recapture."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.compression_observation import refresh_action
from orchestrator.handoff_boundary import authorization_scope
from orchestrator.state import Stage,Mode


@pytest.mark.parametrize('fault',['','other_input','active','pending','other_scope','wrong_stage','not_held'])
def test_only_execution_approval_changed(fault):
    state = SimpleNamespace(stage=Stage.EQUIPMENT,mode=Mode.LIVE,run_id='R',active_goal='goal',
        loop_count=0,current_experiment_spec=dict(specimen_id='one',equipment_agentic_confirm_execute=False),
        run_metadata={},stop_requested=False,safe_stop_requested=False,emergency_stop_requested=False)
    m = state.run_metadata
    scope = dict(run_id='R',loop=0,specimen_id='one')
    m['orchestrator_observation_task']=dict(checkpoint='entry:aa',scope=scope,authorization=authorization_scope(state))
    m['orchestrator_waiting_entry']='entry:aa'
    m['orchestrator_observation_refresh']=dict(status='waiting',held_checkpoint='entry:aa',scope=deepcopy(scope),
                                               kind='entry',held_stage='equipment',action='refresh_observation')
    state.current_experiment_spec['equipment_agentic_confirm_execute']=True
    if fault=='other_input':state.current_experiment_spec['speed']=2
    if fault=='active':m['equipment_result']={'ok':True}
    if fault=='pending':m['orchestrator_pending_handoff']='next'
    if fault=='other_scope':m['orchestrator_observation_refresh']['scope']['loop']=1
    if fault=='wrong_stage':state.stage=Stage.MANIPULATION
    if fault=='not_held':m['orchestrator_waiting_entry']='other'
    if fault:
        with pytest.raises(ValueError):
            refresh_action(state)
    else:
        assert refresh_action(state)==dict(action='refresh_observation',held_checkpoint='entry:aa',**scope)
