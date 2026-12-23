"""MAN startup rejection evidence, using fake feedback and a temporary workcell only."""
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from device_bridges.lerobot import owner_status, saved_runs, task_console
from device_bridges.lerobot.providers.rebot.provider import RebotProvider
from experiments.workcell import Workcell


@pytest.fixture
def setup(tmp_path, monkeypatch):
    cell = Workcell(tmp_path)
    monkeypatch.setattr(task_console, '_workcell', lambda: cell)
    provider = RebotProvider(paths=SimpleNamespace(state_root=tmp_path, runtime_root=tmp_path, workcell_root=tmp_path))
    t = time.time()
    fault = 'left: Motor 3 on can1: no fresh mode 2 status'
    msg = 'Existing motor fault retained: ' + fault
    lifecycle = dict(timestamp=t + 2, phase='startup_failed', error=msg)
    old = dict(fault=fault, timestamp=t - 500, first_fault_timing={'left': dict(error=fault[6:], timestamp=t-501)},
               side_errors={'left':'secondary position timeout'})
    (tmp_path/'motor-control-state.json').write_text(json.dumps(old))
    data = dict(old, enabled=False, manual_enable=True, planning_support=True, pid=222,
                tracking=dict(left=False,right=False), support_torque={}, commanded_velocity={},
                last_submitted_arm_rad={}, last_accepted_reference_rad={}, references=0,
                local_trajectory=False, local_trajectories={}, feedback_errors={},
                startup_reset_result='', motor_fault_incident=None, recovery=dict(busy=False,phase='IDLE'))
    data['timestamp'] = t + 2.1
    before = dict(motor_pids=[],container_running=False,fault=fault)
    after = dict(before, motor_pids=[222],enabled=False,status_age_s=.15,side_errors=old['side_errors'],lifecycle=lifecycle)
    result = dict(success=False,returncode=1,output='rebot-planning: '+msg+'\n')
    calls = []

    def action(name, operation, payload):
        assert name == 'planning'
        calls.append(operation)
        if operation == 'start':
            assert payload == {'mode':'planning','auto_reset_errors':False,'headless':True}
            return result
        assert operation == 'status'
        return dict(success=True,output=json.dumps(after if 'start' in calls else before))
    monkeypatch.setattr(provider, 'service_action', action)
    monkeypatch.setattr(provider, '_reader_start', Mock(return_value=t+1), raising=False)
    monkeypatch.setattr(provider, 'can_status', lambda: {})
    identity = dict(owner='registered_controller',controller_pid=222,joint_samples=14)
    monkeypatch.setattr(owner_status, 'controller', lambda *_: identity)
    monkeypatch.setattr(owner_status, 'snapshot', lambda _: data)
    monkeypatch.setattr(time, 'time', lambda: t+2.2 if 'start' in calls else t)
    return SimpleNamespace(**locals())


def prepare(setup):
    with saved_runs.startup_scope('review', 'planning', lambda: None):
        return saved_runs.prepare_service(setup.provider, dict(run_id='review',service_id='planning',confirm_live_execute=True))


def test_terminal_feedback_only_startup_rejection_releases_only_service(setup):
    out = prepare(setup)
    assert setup.cell.occupied() == []
    assert out['success'] is False and out['message'] == setup.msg
    assert out['failure_code'] == 'RS_PLANNING_STARTUP_REJECTED'
    assert out['outcome'] == 'startup_failed' and 'not_dispatched' not in out
    assert setup.calls == ['status','start','status']
    assert setup.cell.begin_manual('rs.service.start')


@pytest.mark.parametrize('change', [
    'lost','nonzero','wrong_message','late_output','existing','new_fault','running','started',
    'new_pid','unknown_owner','short','active','armed','commanded','trajectory','reset','recovery',
    'fault_changed','timing_changed','stale','reused','failed_status'])
def test_unconfirmed_readback_never_releases(setup, change):
    s = setup
    if change == 'lost':s.result.update(outcome='unknown')
    if change == 'nonzero':s.result.update(returncode=3)
    if change == 'wrong_message':s.result.update(output='rebot-planning: start failed')
    if change == 'late_output':s.result['output']+='new event\n'
    if change == 'existing':s.before.update(motor_pids=[222], enabled=True, fault='', tracking=dict(left=False,right=False),status_age_s=.25)
    if change == 'new_fault':s.after.update(fault='other')
    if change == 'running':s.after['container_running']=True
    if change == 'started':s.lifecycle['phase']='starting'
    if change == 'new_pid':s.after['motor_pids']=[223]
    if change == 'unknown_owner':s.identity['owner']='unverified'
    if change == 'short':s.identity['joint_samples']=13
    if change == 'active':s.data['tracking']['left']=True
    if change == 'armed':s.data['enabled']=True
    if change == 'commanded':s.data['commanded_velocity']={'left':[0]*6}
    if change == 'trajectory':s.data['local_trajectory']=True
    if change == 'reset':s.data['startup_reset_result']='started'
    if change == 'recovery':s.data['recovery']['busy']=True
    if change == 'fault_changed':s.data['fault']='other'
    if change == 'timing_changed':s.data['first_fault_timing']={}
    if change == 'stale':s.after['status_age_s']=5
    if change == 'reused':s.provider._reader_start.return_value=s.t-80
    if change == 'failed_status':s.after.clear()
    out=prepare(s)
    assert out['success'] is False and not out.get('not_dispatched') and not out.get('startup_failure')
    assert s.cell.occupied() == ['utm_platen']


def test_existing_manual_ticket_only_the_same_launch(setup):
    s = setup
    key = s.cell.begin_manual('rs.service.start')
    s.calls.append('start')
    assert s.provider.failed_planning_start(expected_pid=999) is None
    proof = s.provider.failed_planning_start(expected_pid=222)
    assert proof
    assert not s.cell.record_manual(key,proof)
    assert not s.cell.record_manual(key,dict(proof,unknown=True),synchronous=True)
    with s.cell.transaction() as db:
        db.execute("UPDATE manual_actions SET created = datetime('now', '+1 minute')")
    assert not s.cell.record_manual(key,proof,synchronous=True)
    with s.cell.transaction() as db:
        db.execute("UPDATE manual_actions SET created = datetime('now', '-1 minute')")
    assert s.cell.record_manual(key,proof,synchronous=True)
    assert not s.cell.record_manual(key,proof,synchronous=True)
    other=s.cell.begin_manual('rs.run.start')
    assert not s.cell.record_manual(other,proof,synchronous=True)
    assert s.cell.occupied() == ['utm_platen']


def test_detached_reader_does_not_misreport_a_current_communication_failure(setup, monkeypatch):
    monkeypatch.setattr(owner_status, 'link_progress', lambda d: {'phase':'handoff_required','restored':True})
    out = prepare(setup)
    assert not out['success'] and setup.cell.occupied() == []
    assert out['message']=='Motor feedback restored; powered joints have no verified HOLD handoff'


_HANDOFF = 'HOLD handoff required for running motors'
_FEEDBACK = 'Motor feedback restored; powered joints have no verified HOLD handoff'


def handoff(s):
    """The reader resolved a historical timeout during this launch, without claiming HOLD."""
    sampled = s.t + 1.5
    history = dict(phase='feedback_restored', fault=s.fault, recovered_at=sampled + .01)
    archive = dict(history, first_fault_timing=s.old['first_fault_timing'], side_errors={
        'left': 'robstride_get_param_f32_host_id failed: parameter 0x7019 not received within 100ms for host_id 0xFD'})
    s.before['side_errors'] = archive['side_errors'].copy()
    s.saved = dict(fault=_HANDOFF, timestamp=sampled + .02, side_errors={}, first_fault_timing={},
                   last_link_recovery=archive)
    s.after.update(fault=_HANDOFF, side_errors={})
    s.lifecycle['error'] = _HANDOFF
    s.result['output'] = 'rebot-planning: ' + _HANDOFF + '\n'
    serials = dict(left='A', right='B')
    s.data.update(fault=_HANDOFF, side_errors={}, first_fault_timing={}, hold_requested=True,
                  last_link_recovery=history, controller_running=True, feedback_modes_available=True,
                  link_recovery=dict(phase='handoff_required', restored=True, sampled_at=sampled, samples=2,
                                     running=dict(left=7,right=7)), adapter_serials=serials,
                  raw={k:[0.]*7 for k in serials}, last_mode_observation=dict(
                      diagnostic_only=True, pid=s.data['pid'], started=sampled-.1, sampled_at=sampled,
                      adapter_serials=serials, arms={k:[dict(id=i,mode=2,flags=0,at=sampled)
                                                       for i in range(1,8)] for k in serials}))


def test_handoff_required_releases_rejected_start_but_not_a_second_launch(setup):
    handoff(setup)
    (setup.tmp_path/'motor-control-state.json').write_text(json.dumps(setup.saved))
    out = prepare(setup)
    assert setup.cell.occupied() == []
    assert out['success'] is False and out['outcome']=='startup_failed'
    assert out['failure_code']=='RS_PLANNING_STARTUP_REJECTED' and out['message']==_FEEDBACK
    assert 'not_dispatched' not in out and out['startup_failure']['feedback_only']
    assert setup.calls==['status','start','status']
    again=prepare(setup)
    assert again['success'] is False and again['not_dispatched'] and setup.cell.occupied()==[]
    assert setup.calls==['status','start','status','status']


def test_handoff_reconciliation_requires_matching_live_pid(setup):
    handoff(setup)
    (setup.tmp_path/'motor-control-state.json').write_text(json.dumps(setup.saved))
    setup.calls.append('start')
    assert setup.provider.failed_planning_start(expected_pid=223) is None
    out=setup.provider.failed_planning_start(expected_pid=222)
    assert out['success'] is False and out['message']==_FEEDBACK


@pytest.mark.parametrize('change', [
    'missing','history_changed','other_fault','other_side','recent_fault','other_launch','late_commit',
    'pending','not_restored','outdated','flag','motion','active','reported','new_error','reader_mismatch',
    'controller_fault','bad_lifecycle','bad_output','wrong_exit','lost','unknown','stale','wrong_phase'])
def test_unconfirmed_handoff_never_releases(setup, change):
    s=setup
    handoff(s)
    archive=s.saved['last_link_recovery']
    if change=='missing':s.saved.pop('last_link_recovery')
    if change=='history_changed':archive['fault']='left: motor 4 error'
    if change=='other_fault':s.before['fault']='left: Motor 2 on can1: no fresh mode 2 status'
    if change=='other_side':s.before['side_errors']={'right':'secondary'}
    if change=='recent_fault':archive['first_fault_timing']['left']['timestamp']=s.t+1.1
    if change=='other_launch':
        s.data['last_link_recovery']['recovered_at']=archive['recovered_at']=s.t-10
        s.saved['timestamp']=s.t-9
    if change=='late_commit':s.saved['timestamp']=s.t+2.1
    if change=='pending':s.data['link_recovery']['phase']='confirming'
    if change=='not_restored':s.data['link_recovery']['restored']=False
    if change=='outdated':s.data['last_mode_observation']['sampled_at']=s.t
    if change=='flag':s.data['last_mode_observation']['arms']['right'][3]['flags']=16
    if change=='motion':s.data['last_submitted_arm_rad']={'left':[0]*6}
    if change=='active':s.after['container_running']=True
    if change=='reported':archive['first_fault_timing']['left']['exception']='MotorFault'
    if change=='new_error':s.saved['side_errors']=s.data['side_errors']=s.after['side_errors']={'left':'new'}
    if change=='reader_mismatch':s.identity['controller_pid']=223
    if change=='controller_fault':s.data['motor_fault_incident']={'side':'right'}
    if change=='bad_lifecycle':s.lifecycle['error']=s.msg
    if change=='bad_output':s.result['output']='rebot-planning: '+s.msg
    if change=='wrong_exit':s.result['returncode']=2
    if change=='lost':s.result['outcome']='unknown'
    if change=='unknown':archive['side_errors']['left']=s.before['side_errors']['left']='unknown'
    if change=='stale':s.after['status_age_s']=2
    if change=='wrong_phase':s.data['last_link_recovery']['phase']=archive['phase']='stopped'
    (s.tmp_path/'motor-control-state.json').write_text(json.dumps(s.saved))
    out=prepare(s)
    assert not out['success'] and not out.get('not_dispatched') and not out.get('startup_failure')
    assert s.cell.occupied()==['utm_platen']
