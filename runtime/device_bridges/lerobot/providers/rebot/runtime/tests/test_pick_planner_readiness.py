"""Planner recovery must finish before capture/motion, using no live ROS or process."""
from collections import deque
import errno
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import pick_planner_worker as planner


class FakeProcess:
    def __init__(self, initial, responses):
        reader, self.writer = os.pipe()
        self.stdout = os.fdopen(reader, 'rb', buffering=0)
        self.stdin = NS(write=self.request, close=self.finish)
        self.responses = deque(responses)
        self.requests = []
        self.returncode = None
        self.pid = 12
        os.write(self.writer, initial)

    def request(self, line):
        self.requests.append(json.loads(line))
        response = self.responses.popleft() if self.responses else {'ok': True}
        if callable(response):
            response = response(self.requests[-1])
        os.write(self.writer, b'REBOT_PICK_PLAN ' + json.dumps(response).encode() + b'\n')

    def poll(self):
        return self.returncode

    def finish(self):
        if self.returncode is None:
            self.returncode = 0
            os.close(self.writer)

    def wait(self, **_):
        self.finish()
        return self.returncode

    def kill(self):
        self.finish()


@pytest.fixture
def fake_workers(monkeypatch, tmp_path):
    (tmp_path / '.runtime/task-console').mkdir(parents=True)
    monkeypatch.setattr(planner, 'ROOT', tmp_path)
    plans = deque()
    processes = []
    def spawn(*args, **kwargs):
        initial, responses = plans.popleft() if plans else (
            b'REBOT_PICK_STAGE parameters\nREBOT_PICK_STAGE native_load\nREBOT_PICK_PLAN {"ok":true}\n', [])
        process = FakeProcess(initial, responses)
        processes.append(process)
        return process
    monkeypatch.setattr(planner.subprocess, 'Popen', spawn)
    monkeypatch.setattr(planner.subprocess, 'run', lambda *a, **k: pytest.fail('No external process'))
    yield plans, processes
    for process in processes:
        process.finish()
        process.stdout.close()


def test_preflight_validates_ready_worker_and_preserves_the_plan_request(fake_workers, tmp_path):
    _, processes = fake_workers
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.warm()
    worker.warm()
    worker.plan('/data/graspnet-mtc-request', lambda: False)
    assert len(processes) == 1
    assert processes[0].requests == [{'warm': True}, {'warm': True}, {'directory': '/data/graspnet-mtc-request'}]
    status = worker.status()
    assert status['ready'] and status['state'] == 'ready'
    assert set(status['stages_s']) == {'launch_setup', 'parameters', 'native_load'}
    assert all(value >= 0 for value in status['stages_s'].values())
    assert sum(status['stages_s'].values()) == pytest.approx(status['startup_s'])
    assert status['check_s'] >= 0
    assert status['preload_s'] >= status['check_s']
    worker.close()


def test_status_is_not_ready_while_configuration_check_is_in_progress(fake_workers, tmp_path):
    plans, _ = fake_workers
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    observed = []
    def reply(request):
        # Called while warm owns the operation lock: status must stay nonblocking.
        observed.append(worker.status())
        return {'ok': True}
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [reply]))
    worker.warm()
    assert observed[0]['state'] == 'checking'
    assert observed[0]['stage'] == 'configuration' and not observed[0]['ready']
    assert worker.status()['ready']
    worker.close()


def test_normal_plan_keeps_existing_configuration_reload(fake_workers, tmp_path):
    plans, processes = fake_workers
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [{'ok':False, 'reload':True, 'error':'changed'}]))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.plan('/data/graspnet-mtc-request', lambda: False)
    assert [p.requests for p in processes] == [[{'directory':'/data/graspnet-mtc-request'}]] * 2
    worker.close()


def test_config_invalidation_is_reloaded_during_preflight_not_first_plan(fake_workers, tmp_path):
    plans, processes = fake_workers
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [
        {'ok': False, 'reload': True, 'error': 'Active MoveIt planning configuration changed'}]))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.warm()
    worker.plan('/data/graspnet-mtc-request', lambda: False)
    assert len(processes) == 2
    assert processes[0].requests == [{'warm': True}]
    assert processes[1].requests == [{'warm': True}, {'directory': '/data/graspnet-mtc-request'}]
    assert worker.status()['reload_reason'] == 'Active MoveIt planning configuration changed'
    worker.close()


def test_failed_preload_retains_stage_and_error_then_recovers(fake_workers, tmp_path):
    plans, _ = fake_workers
    plans.append((b'REBOT_PICK_STAGE parameters\nREBOT_PICK_PLAN {"ok":false,"error":"move_group unavailable"}\n', []))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    with pytest.raises(RuntimeError, match='move_group unavailable'):
        worker.warm()
    failed = worker.status()
    assert not failed['ready'] and failed['state'] == 'failed'
    assert failed['stage'] == 'parameters'
    assert 'move_group unavailable' in failed['error']
    assert failed['startup_s'] >= 0
    worker.warm()
    assert worker.status()['ready'] and worker.status()['error'] == ''
    records = [json.loads(line.removeprefix('REBOT_PICK_PRELOAD '))
               for line in (tmp_path / 'planner.log').read_text().splitlines()
               if line.startswith('REBOT_PICK_PRELOAD ')]
    assert any(row['state'] == 'failed' and 'move_group unavailable' in row['error'] for row in records)
    assert records[-1]['state'] == 'ready'
    worker.close()


@pytest.mark.parametrize('startup_failure', [False, True])
def test_telemetry_write_failure_cannot_change_readiness_or_skip_cleanup(fake_workers, monkeypatch, tmp_path, startup_failure):
    plans, processes = fake_workers
    if startup_failure:
        plans.append((b'REBOT_PICK_PLAN {"ok":false,"error":"native initialization failed"}\n', []))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    original = Path.open
    def open_file(path, mode='r', *args, **kwargs):
        if path == worker.log and mode == 'a' and worker._startup_started is None:
            raise OSError(errno.ENOSPC, 'No space left on device')
        return original(path, mode, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', open_file)
    if startup_failure:
        with pytest.raises(RuntimeError, match='native initialization failed'):
            worker.warm()
        assert processes[0].poll() is not None and worker._folder is None
        assert 'native initialization failed' in worker.status()['error']
    else:
        worker.warm()
        assert worker.status()['ready'] and processes[0].poll() is None
    assert 'No space left on device' in worker.status()['telemetry_error']
    assert worker._startup_started is None and worker._stage_started is None
    worker.close()


def test_failed_readiness_timing_excludes_process_teardown(fake_workers, monkeypatch, tmp_path):
    plans, processes = fake_workers
    clock = [10.]
    monkeypatch.setattr(planner.time, 'monotonic', lambda: clock[0])
    def fail_request(_):
        clock[0] += .25
        original = processes[0].wait
        def slow_cleanup(**kwargs):
            clock[0] += 2.4
            return original(**kwargs)
        processes[0].wait = slow_cleanup
        raise ConnectionError('native response disconnected')
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [fail_request]))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    with pytest.raises(ConnectionError, match='native response disconnected'):
        worker.warm()
    assert worker.status()['check_s'] == pytest.approx(.25)
    assert worker.status()['preload_s'] == pytest.approx(2.65)
    worker.close()


@pytest.mark.parametrize('error', ['Active MoveIt configuration service unavailable',
                                 'Active MoveIt configuration read timed out'])
def test_plan_configuration_failure_revokes_readiness_until_revalidated(fake_workers, tmp_path, error):
    plans, processes = fake_workers
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [
        {'ok': True}, {'ok': False, 'configuration_ready': False, 'error': error}, {'ok': True}]))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.warm()
    with pytest.raises(RuntimeError, match=error):
        worker.plan('/data/graspnet-mtc-request', lambda: False)
    failed = worker.status()
    assert failed['state'] == 'failed' and not failed['ready']
    assert failed['stage'] == 'configuration' and failed['error'] == error
    assert processes[0].poll() is None
    worker.warm()
    assert worker.status()['ready'] and worker.status()['error'] == ''
    assert len(processes) == 1
    worker.close()


def test_trajectory_rejection_keeps_validated_worker_ready(fake_workers, tmp_path):
    plans, processes = fake_workers
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [
        {'ok': True}, {'ok': False, 'configuration_ready': True, 'error': 'No feasible trajectory'}]))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.warm()
    with pytest.raises(RuntimeError, match='No feasible trajectory'):
        worker.plan('/data/graspnet-mtc-request', lambda: False)
    assert worker.status()['ready'] and worker.status()['state'] == 'ready'
    assert worker.status()['error'] == '' and processes[0].poll() is None
    worker.close()


def test_preflight_cancellation_does_not_launch_or_wait_for_an_active_plan(fake_workers, tmp_path):
    _, processes = fake_workers
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.lock.acquire()
    try:
        with pytest.raises(InterruptedError, match='canceled'):
            worker.warm(lambda: True)
    finally:
        worker.lock.release()
    assert not processes


def test_status_reports_exited_worker_without_starting_it(fake_workers, tmp_path):
    _, processes = fake_workers
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    worker.warm()
    processes[0].finish()
    assert worker.status()['state'] == 'failed'
    assert not worker.status()['ready']
    assert len(processes) == 1
    worker.close()


def test_canceled_readiness_discards_late_reply_before_next_job(fake_workers, tmp_path):
    plans, processes = fake_workers
    stopped = threading.Event()
    def cancel_before_reply(_):
        stopped.set()
        return {'ok': True}
    plans.append((b'REBOT_PICK_PLAN {"ok":true}\n', [cancel_before_reply]))
    worker = planner.PickPlannerWorker(tmp_path / 'planner.log')
    with pytest.raises(InterruptedError, match='canceled'):
        worker.warm(stopped.is_set)
    assert not worker.status()['ready']
    assert processes[0].poll() is not None
    stopped.clear()
    worker.warm(stopped.is_set)
    assert len(processes) == 2 and worker.status()['ready']
    worker.close()


@pytest.mark.parametrize('outcome', ['ready', 'failed', 'stopped', 'stopped_on_log'])
@pytest.mark.parametrize('operation', ['mtc_transfer_plan', 'mtc_transfer_run'])
def test_search_preflight_happens_before_camera_and_task(monkeypatch, tmp_path, outcome, operation):
    pytest.importorskip('rclpy')
    import grasp_search
    from rebot_vr_mock.grasp_search import Region
    events = []
    class ReadyPlanner:
        def status(self):
            return {'ready': False, 'state': 'failed', 'error': 'previous disconnect'}
        def warm(self, canceled):
            assert not canceled()
            events.append('ready check')
            if outcome == 'failed':
                raise RuntimeError('planner still unavailable')
            if outcome == 'stopped':
                node.stop_event.set()
    def log(event, **data):
        events.append(event)
        if event == 'PICK_PLANNER_PRELOAD' and outcome == 'stopped_on_log':
            node.stop_event.set()
    node = NS(a=NS(output=tmp_path, grasp_backend='graspnet'), region=Region(), side='left', other='right',
              mtc_transfer={'destination':'held_home','source':'printer_left','side':'left','busy':True},
              pick_planner=ReadyPlanner(), models=object(), stop_event=threading.Event(), moving=False, recovery_required=False,
              phase='QUEUED', detail='Planning complete transfer',
              clear_candidates=lambda: None, publish=lambda: None,
              get_logger=lambda: NS(error=lambda _: None),
              camera_controls=NS(open_session=lambda *a:events.append('camera'), finish_session=lambda _:None),
              log=log)
    monkeypatch.setattr(grasp_search.GraspMtcBridge, 'prepare_task_models', lambda *a:events.append('models'))
    monkeypatch.setattr(grasp_search, 'run_transfer', lambda *a:events.append('task'))
    monkeypatch.setattr(grasp_search, 'check_surface_work', lambda *_: None)
    grasp_search.Search.run(node, operation)
    assert events.index('ready check') < events.index('FINISH')
    if outcome != 'ready':
        assert 'camera' not in events and 'task' not in events and 'models' not in events
    if outcome == 'failed':
        assert node.phase == 'FAILED' and 'planner still unavailable' in node.detail
    elif outcome.startswith('stopped'):
        assert node.phase == 'CANCELED'
    else:
        assert events.index('ready check') < events.index('camera') < events.index('task')
