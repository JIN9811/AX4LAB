"""Verify the planner and Windows field substitution with deliberately distinct axes."""
from types import SimpleNamespace

import pytest

from agents.equipment.qm100t_cycle import planned_trial, trial_values
from Pyautogui_server_for_window.bridge import windows_pyautogui_bridge_server as worker


@pytest.mark.parametrize('load',[2000,5000,10000])
def test_reviewed_qm_values_to_worker(load):
    state = SimpleNamespace(run_id='R',experiment_id='E')
    spec = dict(equipment_profile_id='test',specimen_id='one',specimen_size_mm=[48,49,51])
    trial = planned_trial(state,spec,dict(profile_id='test',flow_digest='a'*64,confirmed=True,
        parameters=dict(x_mm=48.,y_mm=49.,z_mm=51.,speed_mm_min=42.5,end_displacement_mm=28.5,load_range_kgf=load)))
    values = trial_values(trial['parameters'],trial['test_no'])
    assert values['size']=='48×49' and values['sample_no']=='0'
    fields = ['test_no','sample_no','x','y','z','end_disp','speed','load_range_kgf']
    sequence = [dict(action='qm100t_trial_input',field=k) for k in fields]
    sequence[-1]['controls'] = {str(n):dict(action='click',target=f'range_{n}',required=True,
        coordinate_fallback=False,image_candidates=['fixture'],region=[1,2,3,4]) for n in (2000,5000,10000)}
    commands = worker._qm_materialize(sequence,values,validate_crop=lambda _: '')
    assert [c['text'] for c in commands[:-1]]==[trial['test_no'],'0','48','49','51','28.5','42.5']
    assert commands[-1]['target']==f'range_{load}'
    with pytest.raises(ValueError):
        worker._qm_materialize(sequence,dict(values,speed=''),validate_crop=lambda _: '')
    with pytest.raises(ValueError):
        planned_trial(state,dict(spec,specimen_size_mm=[49,48,51]),trial)
