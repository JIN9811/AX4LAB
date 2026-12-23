from pathlib import Path

import pytest
import yaml
from orchestrator.module_tools import ModuleToolRegistryProxy
from orchestrator.state import Stage


def test_equipment_exposes_registered_raw_collector_only_in_its_module():
    from agents.equipment.module import EQUIPMENT_MODULE
    import json
    module=yaml.safe_load((Path(__file__).resolve().parents[2]/'graphs/modules/equipment/module.yaml').read_text())['module']
    tool='equipment.pyautogui.collect_qm_raw_csv'
    ModuleToolRegistryProxy(None,module['tools'],Stage.EQUIPMENT)._ensure_allowed(tool)
    assert tool in json.loads(EQUIPMENT_MODULE.descriptor_json)['dependencies']['tools']
    with pytest.raises(PermissionError):
        ModuleToolRegistryProxy(None,[],Stage.EQUIPMENT)._ensure_allowed(tool)


@pytest.mark.parametrize('values,valid',[
    ([(0,0,0),(.2,3,1),(.31,2,2),(.53,4,3)],True),
    ([(0,0,0),(.2,3,1),(.31,0,2),(.53,4,3)],False),
    ([(0,0,0),(.2,3,11),(.31,2,12),(.53,4,13)],False),
    ([(0,0,0),(.2,3,1),(.31,2,2),(.33,4,3)],False)])
def test_qm_contact_requires_sustained_early_measurements(values,valid,tmp_path):
    from agents.equipment.qm_collection_resume import confirm_contact
    path=tmp_path/'raw.csv'
    path.write_text('Time,Load,Disp,Table\nsec,kgf,mm,mm\n'+
                    ''.join(f'{time},{load},{travel},0\n' for time,load,travel in values))
    size=path.stat().st_size
    if valid:
        assert confirm_contact(path,size)
    else:
        with pytest.raises(ValueError):confirm_contact(path,size)
    with pytest.raises(ValueError):confirm_contact(path,size+1)


def test_collection_scope_is_transient_and_rejects_motion():
    from types import SimpleNamespace
    from agents.equipment import qm_collection_resume as res
    args=dict(run_id='R',loop_id=0,specimen_id='S')
    proof=dict(**args,trial={},workflow='W',attempt_id='A',worker='desktop',payload={'id':'file'})
    restart=dict(**args,kind='qm_collection_only',requested_by='operator',attempt_id='A',source_execution_id='W')
    state=SimpleNamespace(run_id='R',loop_count=0,current_experiment_spec=dict(specimen_id='S',qm100t_trial={}),
        run_metadata={'equipment_explicit_restart':restart},is_paused=False,stop_requested=False,
        emergency_stop_requested=False,safe_stop_requested=False)
    assert res.current(state) is None
    with res.admitted(state,proof):
        for step in res.ORDER[:11]:
            with pytest.raises(ValueError):res.restrict_tool(state,'equipment.pyautogui.run',dict(
                program_id=step+'_0_5_0_segment_001',bridge_id='desktop',run_id='R',specimen_id='S'))
        with pytest.raises(ValueError):res.restrict_tool(state,'equipment.pyautogui.collect_qm_raw_csv',{'id':'other'})
        state.stop_requested=True
        with pytest.raises(ValueError):res.current(state)
    assert res.current(state) is None


@pytest.mark.parametrize('busy,active,attached',[(False,False,False),(True,False,False),(False,True,False),(False,False,True)])
def test_archive_review_never_authorizes_robot_output(monkeypatch,busy,active,attached):
    import asyncio
    from device_bridges.lerobot import saved_runs as robot
    from app.qm_collection_review import verify_stationary_workflow
    record=dict(robot_run_id='stored',mtc_task='transfer',research={},receipt={'ok':True})
    async def status(method,path,mode):
        assert method=='GET' and mode=='physical'
        if path=='/runs':
            return {'runs':[dict(id='stored',status='SUCCEEDED')]}
        assert path=='/status'
        return dict(active_run=active,backend=dict(busy=busy,ready=False,connected=True,environment='physical',
                     recovery_required=False,mode='planning',attachment=attached))
    async def receipt(action,payload):
        assert action=='status'
        return record['receipt']
    monkeypatch.setattr(robot,'_request',status)
    monkeypatch.setattr(robot,'_call',receipt)
    if any((busy,active,attached)):
        with pytest.raises(ValueError):asyncio.run(verify_stationary_workflow(record))
    else:
        response=asyncio.run(verify_stationary_workflow(record))
        assert response['robot_ready'] is False and response['robot_motion_authorized'] is False
