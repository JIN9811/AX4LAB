"""Offline lifecycle contracts: no ROS, Docker, camera or motor startup."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import grasp_search_cli as cli


@pytest.fixture
def output(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, 'OUT', tmp_path)
    return tmp_path


def ready_status():
    now = time.time()
    return dict(worker_pid=123, timestamp=now, grasp_backend='yolo_foundationpose',
        models=dict(backend='yolo_foundationpose', state='ready', models={
            'yolo': dict(loaded=True, state='ready', error=''),
            'foundationpose': dict(loaded=True, state='ready', error=''),
            'graspnet': dict(loaded=False, state='unloaded', error='')}),
        pick_planner=dict(state='ready', ready=True, error=''),
        camera_status=dict(cameras={
            'd405_left': dict(mode='auto', state='standby', last_frame_at=None),
            'd405_right': dict(mode='connected', state='streaming', last_frame_at=now),
            'd555': dict(mode='disabled', state='disabled', last_frame_at=None)}))


@pytest.mark.parametrize('mutate,problem', [
    (lambda s: s.update(worker_pid=122), 'worker'),
    (lambda s: s.update(timestamp=time.time()-20), 'stale'),
    (lambda s: s['models']['models']['foundationpose'].update(loaded=False, state='loading'), 'foundationpose'),
    (lambda s: s['pick_planner'].update(ready=False, state='checking'), 'planner'),
    (lambda s: s['camera_status']['cameras']['d405_right'].update(last_frame_at=0), 'd405_right'),
])
def test_readiness_rejects_live_pid_with_incomplete_components(output, monkeypatch, mutate, problem):
    state = ready_status(); mutate(state)
    (output/'status.json').write_text(json.dumps(state))
    monkeypatch.setattr(cli, 'process', lambda *args: 123)
    with pytest.raises(RuntimeError, match=problem):
        cli.wait_search_ready(timeout=0)


def test_readiness_accepts_selected_models_and_configured_cameras_only(output, monkeypatch):
    state = ready_status()
    (output/'status.json').write_text(json.dumps(state))
    monkeypatch.setattr(cli, 'process', lambda *args: 123)
    assert cli.wait_search_ready(timeout=0)['worker_pid'] == 123


def test_enabled_d555_requires_live_tracker_and_fresh_frames(output, monkeypatch):
    (output/'tracking.enabled').touch()
    state = ready_status()
    (output/'status.json').write_text(json.dumps(state))
    monkeypatch.setattr(cli, 'process', lambda name, *args: 123 if name == 'search' else None)
    with pytest.raises(RuntimeError, match='D555'):
        cli.wait_search_ready(timeout=0)
    assert cli.wait_search_ready(timeout=0, include_tracking=False)['worker_pid'] == 123


def test_model_failure_is_immediate_not_full_startup_timeout(output, monkeypatch):
    state = ready_status()
    state['models']['models']['foundationpose'].update(state='error', error='weights missing')
    (output/'status.json').write_text(json.dumps(state))
    monkeypatch.setattr(cli, 'process', lambda *args: 123)
    monkeypatch.setattr(cli.time, 'sleep', lambda _: pytest.fail('terminal failure must not wait'))
    with pytest.raises(RuntimeError, match='weights missing'):
        cli.wait_search_ready(timeout=180)


def test_process_ignores_bad_pid_and_zombie(output):
    (output/'search.pid').write_text('stale garbage')
    assert cli.process('search', 'unused') is None
    child = subprocess.Popen([sys.executable, '-c', 'pass'])
    try:
        (output/'search.pid').write_text(str(child.pid))
        deadline = time.monotonic()+2
        while time.monotonic() < deadline:
            if Path(f'/proc/{child.pid}/stat').read_text().split(') ')[1].startswith('Z '):
                break
            time.sleep(.01)
        assert cli.process('search', sys.executable) is None
    finally:
        child.wait()


def test_ensure_tracking_does_not_restart_healthy_stream(output, monkeypatch):
    (output/'tracking.enabled').touch()
    (output/'tracking-camera.json').write_text(json.dumps(dict(last_frame_at=time.time(), error='')))
    monkeypatch.setattr(cli, 'process', lambda *args: 123)
    monkeypatch.setattr(cli, 'spawn', lambda *args: pytest.fail('streaming tracker must be reused'))
    monkeypatch.setattr(cli.os, 'kill', lambda *args: pytest.fail('streaming tracker must be reused'))
    assert cli.ensure_tracking()['state'] == 'streaming'


def test_disabled_tracking_is_not_enabled_by_ensure(output, monkeypatch):
    monkeypatch.setattr(cli, 'spawn', lambda *args: pytest.fail('disabled camera must stay disabled'))
    assert cli.ensure_tracking()['state'] == 'disabled'
    assert not (output/'tracking.enabled').exists()


def test_shutdown_runs_later_cleanup_after_failure_and_bounds_hung_close():
    import grasp_lifecycle as life
    events = []
    released = threading.Event()
    def failed():
        events.append('failed'); raise RuntimeError('camera unplugged')
    errors = life.close_all([('bad camera', failed), ('hung model', lambda: released.wait()),
                             ('good camera', lambda: events.append('closed'))], timeout=.03)
    released.set()
    assert events == ['failed', 'closed']
    assert len(errors) == 2
    assert 'camera unplugged' in errors[0]
    assert 'timed out' in errors[1]


def test_stop_preserves_tracking_preference_and_closes_actual_owned_process(output, monkeypatch):
    script = output/'tracker.py'
    script.write_text('import time\nwhile True: time.sleep(.05)\n')
    child = subprocess.Popen([sys.executable, str(script)])
    try:
        (output/'tracking.pid').write_text(str(child.pid))
        (output/'tracking.enabled').touch()
        monkeypatch.setattr(cli, 'ROOT', output)
        (output/'tools').mkdir()
        (output/'tools/d555_specimen_tracker.py').symlink_to(script)
        # Preserve the actual command identity while exercising the lifecycle.
        original = cli.process
        monkeypatch.setattr(cli, 'process', lambda name, needle: original(name, str(script)) if name == 'tracking' else None)
        monkeypatch.setattr(cli, 'stop_rviz', lambda: None)
        cli.stop_search(preserve_tracking=True)
        assert (output/'tracking.enabled').is_file()
        assert child.wait(timeout=2) != 0
    finally:
        if child.poll() is None: child.kill()
        child.wait()


def test_stop_attempts_rviz_after_tracker_failure_and_reports_failure(output, monkeypatch):
    events = []
    def fail(*args, **kwargs): raise RuntimeError('tracker still exiting')
    monkeypatch.setattr(cli, 'stop_tracking', fail)
    monkeypatch.setattr(cli, 'process', lambda *args: None)
    monkeypatch.setattr(cli, 'stop_rviz', lambda: events.append('rviz'))
    with pytest.raises(RuntimeError, match='tracker still exiting'):
        cli.stop_search()
    assert events == ['rviz']


def test_rviz_ready_waits_for_ros_node_and_surfaces_process_exit():
    import grasp_lifecycle as life
    states = iter([dict(pid=8, ready=False), dict(pid=8, ready=True)])
    assert life.wait_rviz(lambda: next(states), timeout=.2, interval=0)['pid'] == 8
    with pytest.raises(RuntimeError, match='Ogre resource failure'):
        life.wait_rviz(lambda: dict(pid=None, error='Ogre resource failure'), timeout=0)


def test_rviz_pid_without_node_does_not_mean_ready():
    import grasp_lifecycle as life
    with pytest.raises(RuntimeError, match='RViz.*node'):
        life.wait_rviz(lambda: dict(pid=8, ready=False), timeout=0)


def test_search_shutdown_closes_both_cameras_after_one_failure():
    import grasp_lifecycle as life
    closed = []
    def broken(): raise RuntimeError('left disconnected')
    node = NS(models=NS(closing=threading.Event(), close=lambda: closed.append('models')),
        pick_planner=None, command=lambda op: closed.append(op), worker=None,
        camera_controls=NS(resident={'left':NS(close=broken), 'right':NS(close=lambda: closed.append('right'))}),
        face_dialog=NS(close=lambda: closed.append('dialog')), destroy_node=lambda: closed.append('node'))
    errors = life.shutdown_search(node,NS(shutdown=lambda **kw: closed.append('executor')),
                                  NS(ok=lambda:True,shutdown=lambda:closed.append('ros')),timeout=.1)
    assert errors == ['D405 left: left disconnected']
    assert set(closed) == {'models','stop','right','dialog','executor','node','ros'}


def test_start_readiness_waits_for_shell_to_exec_worker(output, monkeypatch):
    state = ready_status()
    (output/'status.json').write_text(json.dumps(state))
    pids = iter([None, 123])
    monkeypatch.setattr(cli, 'process', lambda *args: next(pids))
    monkeypatch.setattr(cli, 'process_info', lambda pid: {'pid':pid})
    monkeypatch.setattr(cli.time, 'sleep', lambda _: None)
    assert cli.wait_search_ready(timeout=1, expected_pid=123)['worker_pid'] == 123


def test_shutdown_model_pool_failure_still_releases_other_loaded_model():
    import grasp_lifecycle as life
    remaining = [True]
    worker = NS(process=NS(poll=lambda:None if remaining[0] else 0),
                close=lambda: remaining.__setitem__(0, False))
    def broken(): raise RuntimeError('first model close failed')
    node = NS(models=NS(closing=threading.Event(),close=broken,workers={'yolo':worker}),
              pick_planner=None,command=lambda op:None,worker=None,
              camera_controls=NS(resident={}),face_dialog=None,destroy_node=lambda:None)
    errors = life.shutdown_search(node,NS(shutdown=lambda **kw:None),NS(ok=lambda:False))
    assert not remaining[0]
    assert errors == ['models: first model close failed']


def test_stop_worker_exit_without_cleanup_acknowledgement_is_failure(output, monkeypatch):
    monkeypatch.setattr(cli, 'stop_tracking', lambda **kw:None)
    monkeypatch.setattr(cli, '_stop_process', lambda *args, **kw:123)
    monkeypatch.setattr(cli, 'stop_rviz', lambda:None)
    with pytest.raises(RuntimeError, match='cleanup acknowledgement'):
        cli.stop_search()


def test_persisted_stop_errors_remain_retryable(output, monkeypatch):
    monkeypatch.setattr(cli, 'stop_tracking', lambda **kw:None)
    monkeypatch.setattr(cli, '_stop_process', lambda *args, **kw:123)
    monkeypatch.setattr(cli, 'stop_rviz', lambda:None)
    (output/'shutdown.json').write_text(json.dumps(dict(worker_pid=123,errors=['native planner close failed'])))
    with pytest.raises(RuntimeError, match='native planner close failed'):
        cli.stop_search()


def test_tracker_readiness_waits_for_shell_to_exec(output, monkeypatch):
    (output/'tracking-camera.json').write_text(json.dumps(dict(last_frame_at=time.time(),error='')))
    pids = iter([None, 123])
    monkeypatch.setattr(cli, 'process', lambda *args:next(pids))
    monkeypatch.setattr(cli, 'process_info', lambda pid: {'pid':pid})
    monkeypatch.setattr(cli.time, 'sleep', lambda _:None)
    assert cli._wait_tracking(timeout=1, expected_pid=123)['state'] == 'streaming'


def test_ensure_rechecks_stream_after_acquiring_tracking_lock(output, monkeypatch):
    (output/'tracking.enabled').touch()
    (output/'tracking-camera.json').write_text(json.dumps(dict(last_frame_at=time.time(),error='')))
    monkeypatch.setattr(cli, 'process', lambda *args:123)
    monkeypatch.setattr(cli, '_stop_process', lambda *a, **kw:pytest.fail('another ensure already restored streaming'))
    assert cli.tracking(True,reconnect=True,ensure=True)['state'] == 'streaming'


@pytest.mark.parametrize('prior_errors',[[],['model cleanup timed out']])
def test_stop_retry_reaps_recorded_owned_child_and_clears_resolved_failure(output,monkeypatch,prior_errors):
    import grasp_lifecycle as life
    child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
    unrelated=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
    try:
        report=dict(worker_pid=123,errors=prior_errors,owned={
            'complete':True,'processes':[life.process_info(child.pid)]})
        (output/'shutdown.json').write_text(json.dumps(report))
        monkeypatch.setattr(cli,'stop_tracking',lambda **kw:None)
        monkeypatch.setattr(cli,'_stop_process',lambda *a,**kw:None)
        monkeypatch.setattr(cli,'stop_rviz',lambda:None)
        assert cli.stop_search()['stopped']
        assert child.wait(timeout=1)!=0
        assert unrelated.poll() is None
        assert json.loads((output/'shutdown.json').read_text())['errors']==[]
    finally:
        for process in (child,unrelated):
            if process.poll() is None:process.kill()
            process.wait()


def test_cleanup_retry_never_signals_reused_pid_with_changed_start_identity(monkeypatch):
    import grasp_lifecycle as life
    current=life.process_info(os.getpid())
    changed={**current,'started':'older process'}
    monkeypatch.setattr(life.os,'kill',lambda *args:pytest.fail('must not signal a different process'))
    life.reap_owned({'complete':True,'processes':[changed]})


def test_stop_cancellation_event_is_set_before_waiting_for_command_lock():
    import grasp_lifecycle as life
    stopped=threading.Event()
    def command(op):
        assert stopped.is_set(), 'running subprocess needs cancellation before the command lock'
    node=NS(stop_event=stopped,models=NS(closing=threading.Event(),close=lambda:None,workers={}),
        pick_planner=None,command=command,worker=None,camera_controls=NS(resident={}),
        face_dialog=None,destroy_node=lambda:None)
    assert life.shutdown_search(node,NS(shutdown=lambda **kw:None),NS(ok=lambda:False))==[]


def test_shutdown_ownership_includes_separate_session_task_child_and_descendant():
    import grasp_lifecycle as life
    child=subprocess.Popen([sys.executable,'-c',
        'import subprocess,sys,time; p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); print(p.pid,flush=True); time.sleep(60)'],
        stdout=subprocess.PIPE,text=True,start_new_session=True)
    grandchild=int(child.stdout.readline())
    try:
        owned=life.search_owned(NS(child=child,pick_planner=None))
        assert {child.pid,grandchild}.issubset({row['pid'] for row in owned['processes']})
        life.reap_owned(owned)
        assert child.wait(timeout=1)!=0
        assert life.process_info(grandchild) is None
    finally:
        for pid in (child.pid,grandchild):
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
        child.wait();child.stdout.close()


@pytest.mark.parametrize('failing',['operator','browser'])
def test_rviz_does_not_claim_ready_when_required_auxiliary_start_fails(output,monkeypatch,failing):
    def start(name):
        if name==failing:raise OSError(name+' unavailable')
    monkeypatch.setitem(sys.modules,'planning_operator',NS(start=lambda:start('operator')))
    monkeypatch.setitem(sys.modules,'rviz_mtc_browser',NS(start=lambda:start('browser')))
    monkeypatch.setattr(sys,'argv',['rebot-grasp','rviz'])
    monkeypatch.setattr(cli.subprocess,'check_output',lambda *a,**kw:'["/tmp/params.yaml"]')
    monkeypatch.setattr(cli.subprocess,'run',lambda *a,**kw:NS(returncode=0))
    monkeypatch.setattr(cli,'wait_rviz_ready',lambda:dict(pid=123))
    with pytest.raises(OSError,match=failing+' unavailable'):
        cli.main()


def test_confirmed_native_close_does_not_leave_an_unusable_retry_token():
    import grasp_lifecycle as life
    before={'complete':True,'processes':[],'native_planner':{'folder':'/data/old','pid':None}}
    after=life.search_owned(NS(child=None,pick_planner=NS(_folder=None,_process=None,status=lambda:{'state':'closed'})))
    assert not life.merge_owned(before,after).get('native_planner')


def test_rviz_stop_does_not_treat_reparenting_as_process_exit(monkeypatch):
    original_path=cli.Path
    monkeypatch.setattr(cli,'Path',lambda value: NS(glob=lambda pattern:[NS(name='17')]) if value=='/proc' else original_path(value))
    samples=iter([dict(pid=17,started='1',ppid=6,args=['rviz2','/workspace/config/grasp-search.rviz']),
                  dict(pid=17,started='1',ppid=1,args=['rviz2','/workspace/config/grasp-search.rviz'])])
    monkeypatch.setattr(cli,'process_info',lambda _:next(samples))
    monkeypatch.setattr(cli.os,'kill',lambda *a:None)
    ticks=iter([0,11]);monkeypatch.setattr(cli.time,'monotonic',lambda:next(ticks))
    with pytest.raises(RuntimeError,match='RViz still exiting'):
        cli._container_rviz_stop()


def test_shutdown_ownership_retains_face_dialog_child_for_failed_close_retry():
    import grasp_lifecycle as life
    child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
    try:
        owned=life.search_owned(NS(child=None,pick_planner=None,face_dialog=NS(child=child)))
        assert child.pid in {row['pid'] for row in owned['processes']}
        life.reap_owned(owned)
        assert child.wait(timeout=1)!=0
    finally:
        if child.poll() is None:child.kill()
        child.wait()


def test_process_snapshot_ignores_process_that_exits_between_stat_and_cmdline(tmp_path):
    import grasp_lifecycle as life
    proc=tmp_path/'42';proc.mkdir()
    (proc/'stat').write_text('42 (python) S '+'0 '*18+'500')
    (proc/'cmdline').write_bytes(b'')
    assert life.process_info(42,proc_root=tmp_path) is None
