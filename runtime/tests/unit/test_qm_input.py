import pytest

from device_bridges.windows_pyautogui.qm_input import input_readiness, inspect_input


def sample(worker=8192, target=8192):
    def process(level):
        return dict(available=True,integrity_rid=level,elevated=level>=12288)
    return dict(ok=True,mode='live',desktop_input=dict(available=True,window_station='WinSta0',
        session_connection_state='active',input_desktop='Default',worker_desktop='Default',
        foreground_title='압축시험 시험화면',worker_integrity=process(worker),foreground_integrity=process(target)))


@pytest.mark.parametrize('worker,target,ok',[(8192,8192,True),(12288,12288,True),(8192,12288,False),(12288,8192,True)])
def test_same_or_lower_input_integrity(worker,target,ok):
    status = input_readiness(sample(worker,target))
    assert status['ok'] is ok
    if not ok:
        assert status['failure_code']=='QM_WINDOWS_INPUT_LEVEL_MISMATCH'


@pytest.mark.parametrize('fault',['different_app','locked','no_data','simulator','missing_worker','invalid_level'])
def test_unknown_or_inactive_input_is_not_verified(fault):
    j=sample()
    d=j['desktop_input']
    if fault=='different_app':d['foreground_title']='Unrelated application'
    if fault=='locked':d['input_desktop']='Winlogon'
    if fault=='no_data':j.pop('desktop_input')
    if fault=='simulator':j['mode']='simulator'
    if fault=='missing_worker':d['worker_integrity']['available']=False
    if fault=='invalid_level':d['worker_integrity']['integrity_rid']=False
    assert input_readiness(j)['ok'] is False


def test_preflight_is_read_only_and_pinned():
    class Bridge:
        def health(self,p):
            assert p['bridge_id']=='selected' and p['runtime_mode']=='live'
            return sample()
    assert inspect_input(Bridge(),'selected')['ok']


def test_review_requires_matching_worker_receipt_and_permission():
    from app.qm_pointer_review import worker_check
    from types import SimpleNamespace
    entries=[{'sequence_id':'test-sequence'}, {'result_ok':False}]
    proof=dict(bridge_url='fixture',receipt=dict(events=entries))
    info=dict(sample(),bridge_url='fixture',auth={'authenticated':True},status='ready')
    audit=dict(ok=True,mode='live',tool='equipment.pyautogui.request_log',bridge_url='fixture',events=entries)
    def read(q):
        assert q['sequence_id']=='test-sequence'
        return audit
    bridge=SimpleNamespace(health=lambda q:info,request_log=read)
    assert worker_check(bridge,{},proof)['ok']
    audit['events']=entries[:1]
    with pytest.raises(ValueError):worker_check(bridge,{},proof)
    info.update(sample(target=12288))
    with pytest.raises(ValueError,match='QM_WINDOWS_INPUT_LEVEL_MISMATCH'):worker_check(bridge,{},proof)


def test_no_restart_authority_from_state_alone():
    from agents.equipment import qm_pointer
    from types import SimpleNamespace
    from experiments.workcell import Busy
    from orchestrator.step_receipt import _recheck_session
    scope = dict(run_id='R',loop_id=0,specimen_id='S')
    request = dict(**scope,kind='qm_pointer_rejection',requested_by='operator',attempt_id='A',source_execution_id='W')
    state = SimpleNamespace(run_id='R',loop_count=0,current_experiment_spec=dict(specimen_id='S',qm100t_trial={}),
        run_metadata={'equipment_explicit_restart':request},is_paused=False,stop_requested=False,
        safe_stop_requested=False,emergency_stop_requested=False)
    with pytest.raises(Busy):_recheck_session(state,'equipment',None)
    proof = dict(**scope,trial={},workflow='W',attempt_id='A')
    with qm_pointer.admitted(state,proof):
        assert _recheck_session(state,'equipment',None)=='W'
        state.stop_requested=True
        with pytest.raises(Busy):_recheck_session(state,'equipment',None)
    assert qm_pointer.current(state) is None
