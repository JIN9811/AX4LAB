import importlib.util
from pathlib import Path
import pytest

spec = importlib.util.spec_from_file_location('planning_cli', Path(__file__).parents[1]/'tools/planning.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

@pytest.fixture(autouse=True)
def isolated_companions(monkeypatch):
    monkeypatch.setattr(cli.Manager, 'check_can', lambda *a: None)
    monkeypatch.setattr(cli.Manager, 'lifecycle_status', lambda *a, **kw: None)
    monkeypatch.setattr(cli.Manager, 'wait_auxiliary', lambda *a: None)


class Fake(cli.Manager):
    def __init__(self):self.events=[]
    def model_status(self):return dict(valid=True,refresh_required=False,joints=[])
    def owners(self):return [123]
    def container_running(self):return True
    def service(self,op,arm='both'):self.events.append(op)
    def wait_idle(self):self.events.append('idle')
    def stop_auxiliary(self):self.events.append('stop auxiliaries')
    def stop_owner(self,pid):self.events.append('close CAN')
    def save_snapshot(self):self.events.append('snapshot')
    def stop_container(self):self.events.append('stop container')
    def rviz(self):self.events.append('ensure search window')
    def reconnect_tracking(self):self.events.append('reconnect D555')


def test_stop_holds_before_closing_can_and_stops_gravity_last():
    m=Fake();m.stop()
    assert m.events==['hold','idle','stop auxiliaries','close CAN','snapshot','stop container']
    assert 'torque-off' not in m.events


def test_hold_failure_does_not_kill_owner_or_gravity():
    m=Fake()
    def fail(*args):raise RuntimeError('HOLD failed')
    m.service=fail
    with pytest.raises(RuntimeError):m.stop()
    assert m.events==[]


def test_multiple_owners_are_rejected():
    m=Fake();m.owners=lambda:[123,456]
    with pytest.raises(RuntimeError):m.stop()
    assert m.events==[]


def test_owner_command_keeps_verified_motion_settings():
    command=cli.owner_command()
    for flag in ['--manual-enable','--preserve-planning-support','--gravity-compensation']:
        assert flag in command
    assert command[command.index('--gravity-ipc-address')+1]=='rebot-planning-gravity-73'
    assert '--local-trajectory' not in command
    assert '--trajectory-velocity' not in command
    assert command[command.index('--command-interpolation')+1]=='linear'
    assert command[command.index('--gripper-damping')+1]=='0.75'


def test_start_orders_measured_owner_before_model_and_torque_after_readiness(monkeypatch):
    events=[]
    m=cli.Manager()
    m.owners=lambda:[]
    m.container_running=lambda:False
    m.start_owner=lambda:events.append('read measured pose')
    m.prepare_snapshot=lambda:events.append('seed from retained target')
    m.service=lambda op:events.append(op)
    m.state=lambda fresh:dict(gravity_ready=True)
    m.rearm=lambda:events.append('resume proxy')
    m.rviz=lambda:events.append('ensure search window')
    m.reconnect_tracking=lambda:events.append('reconnect D555')
    monkeypatch.setattr(cli,'run',lambda args:events.append('start container') or 'started')
    m.start()
    assert events==['read measured pose','seed from retained target','start container','ready','torque-on','resume proxy','ensure search window','reconnect D555']


def test_start_is_idempotent_and_does_not_reenable_existing_session():
    m=Fake();m.state=lambda fresh:dict(fault='',enabled=True,released_sides=[])
    m.start()
    assert m.events==['ready','ensure search window','reconnect D555']


def test_retry_resumes_existing_off_owner_without_duplicate_can_process(monkeypatch):
    m=Fake();m.container_running=lambda:False
    m.state=lambda fresh=False:dict(pid=123,timestamp=cli.time.time(),fault='',feedback_errors={},
        enabled=False,raw={'left':[0.]*7,'right':[0.]*7},tracking={'left':False,'right':False},gravity_ready=True)
    m.start_owner=lambda:pytest.fail('Existing owner must be reused')
    m.prepare_snapshot=lambda:m.events.append('snapshot')
    monkeypatch.setattr(cli,'run',lambda args:m.events.append('start container') or 'started')
    m.start()
    assert m.events==['snapshot','start container','ready','torque-on','rearm','ensure search window','reconnect D555']


def test_partial_start_reports_gripper_error_without_resetting_or_enabling(monkeypatch):
    m=Fake();m.container_running=lambda:False
    m.state=lambda fresh=False:dict(pid=123,timestamp=cli.time.time(),fault='',raw={},
        feedback_errors={'right':'Gripper encoder turn unresolved'})
    with pytest.raises(RuntimeError,match='right.*Gripper encoder turn unresolved'):m.start()
    assert m.events==[]


def test_cold_start_surfaces_feedback_error_instead_of_generic_timeout(monkeypatch,tmp_path):
    from types import SimpleNamespace
    m=cli.Manager()
    monkeypatch.setattr(cli,'LOG',tmp_path/'motor.log')
    monkeypatch.setattr(cli,'ros_command',lambda args:args)
    monkeypatch.setattr(cli.subprocess,'Popen',lambda *args,**kwargs:SimpleNamespace(poll=lambda:None))
    m.state=lambda:dict(timestamp=cli.time.time(),raw={},feedback_errors={'left':'Gripper encoder turn unresolved'})
    with pytest.raises(RuntimeError,match='left.*Gripper encoder turn unresolved'):m.start_owner()


@pytest.mark.parametrize('enabled,released',[(False,['left','right']),(True,['right'])])
def test_start_after_reset_enables_before_querying_retained_target(enabled,released):
    m=Fake();m.state=lambda fresh:dict(fault='',enabled=enabled,released_sides=released,gravity_ready=True)
    def no_target_yet():raise RuntimeError('No fresh retained target; model not refreshed')
    m.model_status=no_target_yet
    m.rearm=lambda:m.events.append('resume proxy')
    m.start()
    assert m.events==['ready','torque-on','resume proxy','ensure search window','reconnect D555']


def test_existing_off_session_requires_readiness_before_enable():
    m=Fake();m.state=lambda fresh:dict(fault='',enabled=False,released_sides=['left','right'])
    def unavailable(op,arm='both'):
        m.events.append(op)
        raise RuntimeError('MoveIt unavailable')
    m.service=unavailable
    with pytest.raises(RuntimeError,match='MoveIt unavailable'):m.start()
    assert m.events==['ready']


def test_start_after_reset_does_not_continue_when_enable_fails():
    m=Fake();m.state=lambda fresh:dict(fault='',enabled=False,released_sides=['left','right'])
    def service(op,arm='both'):
        m.events.append(op)
        if op=='torque-on':raise RuntimeError('Motor feedback missing')
    m.service=service
    with pytest.raises(RuntimeError,match='Motor feedback missing'):m.start()
    assert m.events==['ready','torque-on']


def test_existing_motor_fault_still_blocks_start_without_reset():
    m=Fake();m.state=lambda fresh:dict(fault='right: motor 2 fault 18',enabled=False)
    m.auto_reset_errors=False
    with pytest.raises(RuntimeError,match='motor 2 fault 18'):m.start()
    assert m.events==[]


def test_existing_fault_is_reset_before_enable_using_existing_service():
    m=Fake();state=dict(fault='previous fault',enabled=True,released_sides=[],gravity_ready=True)
    m.state=lambda fresh:dict(state)
    def service(op,arm='both'):
        m.events.append(op)
        if op=='reset-errors':state.update(fault='',enabled=False,released_sides=['left','right'])
    m.service=service;m.rearm=lambda:m.events.append('resume proxy')
    m.start()
    assert m.events==['reset-errors','ready','torque-on','resume proxy','ensure search window','reconnect D555']
    assert 'torque-off' not in m.events


@pytest.mark.parametrize('reason',['motor torque is ON/HOLD','fresh stopped state unavailable'])
def test_failed_automatic_reset_never_disables_or_enables(reason):
    m=Fake();m.state=lambda fresh:dict(fault='old fault',enabled=False,released_sides=['left','right'])
    def service(op,arm='both'):
        m.events.append(op);raise RuntimeError(reason)
    m.service=service
    with pytest.raises(RuntimeError,match=reason):m.start()
    assert m.events==['reset-errors']


def test_cold_owner_reset_flag_is_opt_in_at_motor_owner_boundary():
    assert '--startup-reset-if-off' in cli.owner_command(startup_reset=True)
    assert '--startup-reset-if-off' not in cli.owner_command(startup_reset=False)


@pytest.mark.parametrize('enabled',[True,False])
@pytest.mark.parametrize('separate_scope',[False,True])
def test_start_owner_passes_conditional_reset_option_to_single_process(monkeypatch,tmp_path,enabled,separate_scope):
    from types import SimpleNamespace
    import time
    commands=[];m=cli.Manager();m.auto_reset_errors=enabled
    m.separate_owner_scope=separate_scope
    monkeypatch.setattr(cli,'LOG',tmp_path/'motor.log')
    monkeypatch.setattr(cli,'ros_command',lambda args:args)
    def spawn(args,**kwargs):commands.append(args);return SimpleNamespace(poll=lambda:None)
    monkeypatch.setattr(cli.subprocess,'Popen',spawn)
    m.state=lambda:dict(timestamp=time.time(),raw={'left':[],'right':[]},fault='',startup_reset_result='checked')
    m.start_owner()
    assert len(commands)==1
    assert ('--startup-reset-if-off' in commands[0]) is enabled
    assert ('--scope' in commands[0]) is separate_scope
    assert '--command' not in commands[0]


def test_reset_uses_running_native_owner_before_standalone_can(monkeypatch):
    from src.rebot_vr_mock.rebot_vr_mock import teleop_reset
    m=Fake();m.owners=lambda:[]
    m.one_shot=lambda *args:m.events.append('one-shot')
    monkeypatch.setattr(teleop_reset,'request_reset',lambda arm:m.events.append(arm) or 'confirmed')
    m.reset('right')
    assert m.events==['right']


def test_torque_on_without_owner_does_not_use_one_shot():
    m=Fake();m.owners=lambda:[]
    m.one_shot=lambda *args:m.events.append('one-shot')
    with pytest.raises(RuntimeError):m.torque(True,'both')
    assert m.events==[]


def test_start_readiness_failure_never_enables_torque(monkeypatch):
    m=Fake();m.owners=lambda:[];m.container_running=lambda:False
    m.start_owner=lambda:None;m.prepare_snapshot=lambda:None
    monkeypatch.setattr(cli,'run',lambda args:'started')
    def service(op):
        m.events.append(op)
        raise RuntimeError('PTP missing')
    m.service=service
    with pytest.raises(RuntimeError):m.start()
    assert m.events==['ready']

def test_rearm_refreshes_stale_model_before_proxy_or_motion():
 m=Fake();m.model_status=lambda:dict(valid=False,refresh_required=True,joints=['left_joint2'])
 m.start=lambda:m.events.append('start from current HOLD')
 m.rearm()
 assert m.events==['hold','idle','stop auxiliaries','close CAN','snapshot','stop container','start from current HOLD']
 assert 'torque-off' not in m.events

def test_refresh_does_not_retry_forever():
 m=Fake();m._model_refreshing=True;m.model_status=lambda:dict(valid=False,refresh_required=True)
 with pytest.raises(RuntimeError):m.rearm()
 assert m.events==[]

def test_model_check_failure_keeps_owner_and_gravity_alive():
 m=Fake()
 def fail():raise RuntimeError('No fresh targets')
 m.model_status=fail
 with pytest.raises(RuntimeError):m.rearm()
 assert m.events==[]


def test_rearm_uses_running_proxy_instead_of_restarting_it():
 m=Fake()
 m.proxy_pids=lambda:pytest.fail('Rearm must use the existing execution proxy')
 m.rearm()
 assert m.events==['rearm']

def test_model_status_retries_only_missing_fresh_target_read(monkeypatch):
    calls=[]
    def delayed(args):
        calls.append(args)
        if len(calls)==1:
            raise RuntimeError('RuntimeError: No fresh retained target; model not refreshed')
        return '{"valid": true, "refresh_required": false, "joints": []}'
    monkeypatch.setattr(cli,'run',delayed)
    result=cli.Manager().model_status()
    assert result['valid']
    assert len(calls)==2 and calls[0]==calls[1]
    assert all('model-state' in call[-1] for call in calls)


def test_model_status_freshness_retry_is_bounded(monkeypatch):
    calls=[]
    def missing(args):
        calls.append(args)
        raise RuntimeError('RuntimeError: No fresh retained target; model not refreshed')
    monkeypatch.setattr(cli,'run',missing)
    with pytest.raises(RuntimeError,match='No fresh retained target'):
        cli.Manager().model_status()
    assert len(calls)==2


def test_model_status_does_not_retry_other_failures(monkeypatch):
    calls=[]
    def broken(args):
        calls.append(args)
        raise RuntimeError('MoveIt model unavailable')
    monkeypatch.setattr(cli,'run',broken)
    with pytest.raises(RuntimeError,match='MoveIt model unavailable'):
        cli.Manager().model_status()
    assert len(calls)==1


def resume_state(**updates):
    state = dict(controller_running=True, planning_support=True, enabled=True,
                 released_sides=[], fault='', feedback_errors={}, hold_requested=True,
                 gravity_ready=True, tracking={'left': False, 'right': False})
    state.update(updates)
    return state


def test_operator_resume_reuses_model_refresh_when_torque_is_already_on():
    m = Fake()
    m.state = lambda fresh: resume_state()
    m.model_status = lambda: dict(valid=False, refresh_required=True, joints=['left_joint3'])
    m.start = lambda: m.events.append(('start from HOLD', m.auto_reset_errors))
    m.resume()
    assert m.events == ['hold', 'idle', 'stop auxiliaries', 'close CAN', 'snapshot', 'stop container',
                        ('start from HOLD', False)]


@pytest.mark.parametrize('status', [
    {'enabled': False}, {'released_sides': ['left']}, {'fault': 'J3 fault'},
    {'feedback_errors': {'left': 'stale'}}, {'tracking': {'left': True}},
    {'recovery': {'busy': True}}, {'teaching_rearm': True},
])
def test_operator_resume_rejects_unsafe_or_incomplete_state(status):
    m = Fake()
    m.state = lambda fresh: resume_state(**status)
    with pytest.raises(RuntimeError):
        m.resume()
    assert m.events == []


@pytest.mark.parametrize('worker_running',[False,True])
def test_rviz_uses_search_window_and_reuses_existing_worker(tmp_path,monkeypatch,worker_running):
 import json,grasp_search_cli,planning_services
 services=[]
 monkeypatch.setattr(planning_services,'ensure_services',lambda root:services.append(root) or [])
 monkeypatch.setattr(cli,'ROOT',tmp_path)
 saved=tmp_path/'.runtime/grasp-search/status.json';saved.parent.mkdir(parents=True)
 saved.write_text(json.dumps({'arm':'right','grasp_backend':'yolo_foundationpose'}))
 monkeypatch.setattr(grasp_search_cli,'process',lambda *args:42 if worker_running else None)
 calls=[];monkeypatch.setattr(cli,'run',lambda args,**kw:calls.append([str(a) for a in args]) or 'OK')
 cli.Manager.rviz(Fake())
 assert services==[tmp_path]
 expected=[] if worker_running else [['start','--arm','right','--grasp-backend','yolo_foundationpose']]
 expected.append(['rviz'])
 assert [c[2:] for c in calls]==expected
 assert all(c[1]==str(tmp_path/'tools/grasp_search_cli.py') for c in calls)


def test_rviz_recovers_faulted_search_worker_after_owner_recovery(tmp_path,monkeypatch):
 import json,grasp_search_cli,planning_services
 monkeypatch.setattr(planning_services,'ensure_services',lambda root:[])
 monkeypatch.setattr(cli,'ROOT',tmp_path)
 saved=tmp_path/'.runtime/grasp-search/status.json';saved.parent.mkdir(parents=True)
 saved.write_text(json.dumps({'recovery_required':True,'busy':False}))
 monkeypatch.setattr(grasp_search_cli,'process',lambda *args:42)
 calls=[]
 monkeypatch.setattr(grasp_search_cli,'restart_search_worker',lambda:calls.append('recover search'),raising=False)
 monkeypatch.setattr(cli,'run',lambda args,**kw:calls.append('reuse RViz') or 'OK')
 cli.Manager.rviz(Fake())
 assert calls==['recover search','reuse RViz']


def test_ready_reads_controller_status_in_container_without_host_ros_dependency(monkeypatch):
    calls=[]
    monkeypatch.setattr(cli,'run',lambda args,**kw:calls.append(args) or 'ready')
    cli.Manager().service('ready')
    assert calls[0][:3]==['docker','exec','rebot-planning']
    assert '/workspace/tools/planning_ros.py ready' in calls[0][-1]


def _exited_owner():
    return dict(pid=99999999, controller_running=False, enabled=True, manual_enable=True,
                input_source='direct', planning_support=True, tracking=dict(left=False,right=False),
                teaching={side:dict(phase='HOLD') for side in ('left','right')}, recovery=dict(busy=False))


def test_restore_idle_owner_reuses_moveit_without_reset_or_task(monkeypatch):
    import planning_services
    monkeypatch.setattr(planning_services, 'read_state', lambda _: dict(phase='ready'))
    m = Fake()
    sample = _exited_owner()
    m.state = lambda fresh=False: sample
    m.owners = lambda: [sample['pid']] if sample['controller_running'] else []
    def spawn():
        assert not m.auto_reset_errors
        m.events.append('feedback')
        sample.update(pid=112, controller_running=True, enabled=False, gravity_ready=True,
                      raw=dict(left=[0]*7, right=[0]*7))
    m.start_owner = spawn
    m.start_companions = lambda: m.events.append('companions')
    m.start(restore_pid=sample['pid'])
    assert m.events == ['feedback','ready','torque-on','rearm','companions']
    with pytest.raises(cli.CanPrecheckFailed):
        m.start(restore_pid=99999999)
    assert m.events.count('feedback') == 1


@pytest.mark.parametrize('phase,change', [
    ('stopped', {}), ('stopping', {}), ('ready', {'enabled':False}),
    ('ready', {'hold_requested':True}), ('ready', {'controller_running':True}),
    ('ready', {'fault':'J2'}), ('ready', {'tracking':dict(left=True,right=False)})])
def test_restore_cannot_take_over_stopped_busy_or_faulted_session(monkeypatch,phase,change):
    import planning_services
    monkeypatch.setattr(planning_services, 'read_state', lambda _: dict(phase=phase))
    m = Fake()
    m.owners = lambda: []
    m.state = lambda fresh=False: _exited_owner() | change
    m.start_owner = lambda: pytest.fail('Unexpected owner launch')
    with pytest.raises(cli.CanPrecheckFailed):
        m.start(restore_pid=99999999)
    assert not m.events


def test_reuse_owner_after_combined_gap_does_not_attempt_motor_reset(monkeypatch):
    m = Fake()
    active = dict(pid=123, controller_running=True, enabled=True, released_sides=[], hold_requested=True,
                  gravity_ready=True, tracking={}, feedback_errors={}, fault="left: Motor 3 on can1: no fresh mode 2 status")
    frames = iter([dict(active,link_recovery=dict(phase=phase,restored=False))
                   for phase in ("waiting_feedback","confirming_hold")])
    m.state=lambda fresh: next(frames,dict(active,fault=""))
    monkeypatch.setattr(cli.time, "sleep", lambda _:None)
    m.start()
    assert m.events==['ready','rearm','ensure search window','reconnect D555']


def test_encoder_rejoins_on_existing_owner_and_only_in_idle_feedback_wait(monkeypatch):
    m=Fake()
    waiting=dict(pid=123,controller_running=True,enabled=False,
                 feedback_errors={'left':'Gripper encoder turn unresolved'})
    m.state=lambda fresh:dict(waiting,feedback_errors={})
    monkeypatch.setattr(cli.time, "sleep", lambda _:None)
    assert m.settle_feedback(waiting)["feedback_errors"]=={}
    m.state=lambda fresh:dict(waiting,pid=456)
    with pytest.raises(RuntimeError,match="owner changed"):
        m.settle_feedback(waiting)
    assert m.events==[]


def test_pending_link_never_falls_through_to_automatic_reset(monkeypatch):
    m=Fake()
    m.state=lambda fresh:dict(pid=123,controller_running=True,enabled=True,fault="left: lost feedback",
                              link_recovery=dict(phase="waiting_feedback",restored=False))
    ticks=iter([0.,4.])
    monkeypatch.setattr(cli.time, "monotonic", lambda:next(ticks))
    with pytest.raises(RuntimeError,match="lost feedback"):
        m._start()
    assert m.events==[]


def test_torque_on_uses_new_owner_frame_and_resumes_once():
    m=Fake()
    frames=iter([dict(pid=123,timestamp=0,enabled=False),
                 dict(pid=123,timestamp=cli.time.time()+.2,controller_running=True,enabled=True,
                      released_sides=[],support_torque=dict(left=[],right=[]),hold_requested=True)])
    m.state=lambda:next(frames)
    m.resume=lambda:m.events.append('resume')
    m.torque(True,'both')
    assert m.events==['torque-on','resume']

@pytest.mark.parametrize('arm',['left','right','both'])
def test_manual_reset_routes_isolated_fault_to_hold_only(arm):
    m=Fake()
    m.state=lambda:dict(pid=123,controller_running=True,timestamp=cli.time.time()+.1,
                        isolated_reset_side='left' if arm=='both' else arm)
    m.reset(arm)
    assert m.events==['reset-hold']


@pytest.mark.parametrize('command',['on','off','reset'])
def test_manual_command_never_uses_ambiguous_owner(command):
    m=Fake();m.owners=lambda:[123,124]
    with pytest.raises(RuntimeError,match='Multiple motor owners'):
        if command=='reset':m.reset('both')
        else:m.torque(command=='on','both')
    assert m.events==[]

@pytest.mark.parametrize('partial,holding,container',[(True,True,True),(False,False,True),(False,True,False)])
def test_manual_enable_avoids_rearming_partial_active_or_standalone_owner(partial,holding,container):
    m=Fake()
    m.state=lambda:dict(pid=123,timestamp=cli.time.time()+.1,controller_running=True,enabled=True,
        released_sides=['right'] if partial else [],support_torque=dict(left=[],right=[]),hold_requested=holding)
    m.container_running=lambda:container
    m.torque(True,'left')
    assert m.events==['torque-on']

@pytest.mark.parametrize('reset',[True,False])
def test_startup_observes_post_service_feedback_before_rearm(reset):
    m=Fake()
    frames=iter([dict(timestamp=9.,gravity_ready=True),dict(timestamp=11.,gravity_ready=True)])
    m.state=lambda fresh:next(frames)
    assert m.wait_startup_feedback(10.,reset=reset)['timestamp']==11.


def test_physical_planning_selects_measured_start_and_ignores_old_hold(monkeypatch,tmp_path):
    assert '--measured-start' in cli.owner_command()
    monkeypatch.setattr(cli,'ROOT',tmp_path)
    monkeypatch.setattr(cli,'RUNTIME',tmp_path)
    folder=tmp_path/'.runtime/planning'
    folder.mkdir(parents=True)
    (tmp_path/'tools').mkdir()
    (tmp_path/'tools/physical_planning.launch.py').touch()
    (folder/'planning.rviz').touch()
    (tmp_path/'motor-hold-targets.json').write_text('invalid stale file')
    m=Fake()
    poses={'left':[.12]*7,'right':[.23]*7}
    m.state=lambda fresh:{'raw':poses}
    m.prepare_snapshot()
    arms=cli.json.loads((folder/'recovery-hold.json').read_text())['arms']
    assert all(arms[side]['arm']['target']==q[:6] for side,q in poses.items())


def test_planning_model_reply_tolerates_ros_discovery_warnings(monkeypatch):
    monkeypatch.setattr(cli,'run',lambda args:'[WARN] ROS_LOCALHOST_ONLY is deprecated\n{"valid":true}')
    assert cli.Manager().model_status()['valid']


def test_reopen_includes_the_live_hold_across_load_deflection(tmp_path,monkeypatch):
    monkeypatch.setattr(cli,'ROOT',tmp_path)
    folder=tmp_path/'.runtime/planning'
    folder.mkdir(parents=True)
    (tmp_path/'tools').mkdir()
    (tmp_path/'tools/physical_planning.launch.py').touch()
    (folder/'planning.rviz').touch()
    held=[0.,-.003196,0.,0.,0.,0.]
    measured=[0.,.00072,0.,0.,0.,0.,.78]
    m=Fake()
    m.state=lambda fresh:dict(raw=dict(left=measured,right=measured),enabled=True,
                              last_submitted_arm_rad=dict(left=held,right=held),released_sides=['right'])
    m.prepare_snapshot()
    arms=cli.json.loads((folder/'recovery-hold.json').read_text())['arms']
    assert arms['left']['arm']['target']==held
    assert arms['right']['arm']['target']==measured[:6]


def test_reopen_after_move_group_exit_keeps_the_owner_and_does_not_arm(monkeypatch):
    m=Fake()
    m.container_running=lambda:False
    m.state=lambda fresh:dict(pid=123,controller_running=True,raw=dict(left=[0.]*7,right=[0.]*7))
    m.prepare_snapshot=lambda:m.events.append('snapshot')
    m.explicit_viewer=True
    m.ensure_search=lambda:m.events.append('services')
    m.show_viewer=lambda:m.events.append('viewer')
    monkeypatch.setattr(cli,'run',lambda args:m.events.append(' '.join(args)))
    cli.Manager.rviz(m)
    assert m.events==['snapshot','docker start rebot-planning','viewer','services']


def test_rviz_still_opens_if_search_is_unavailable():
    m=Fake()
    m.explicit_viewer=True
    def failed():
        raise RuntimeError('Wrist unavailable')
    m.ensure_search=failed
    m.show_viewer=lambda:m.events.append('viewer')
    cli.Manager.rviz(m)
    assert m.events==['viewer']


@pytest.mark.parametrize("enabled,kind", [(False,cli.FeedbackOnlyStart),(True,RuntimeError)])
def test_only_fully_disabled_feedback_owner_issues_rejection(enabled,kind,monkeypatch):
    m=Fake()
    m.container_running=lambda:False
    m.state=lambda fresh:dict(pid=123,controller_running=True,enabled=enabled,off_unconfirmed=[],
                released_sides=['left','right'],tracking={'left':False,'right':False},
                recovery={'busy':False},feedback_errors={'left':'Gripper encoder turn unresolved'})
    monkeypatch.setattr(m,'settle_feedback',lambda s:s)
    with pytest.raises(kind) as exc:m.start()
    assert type(exc.value) is kind
    assert m.events==[]
