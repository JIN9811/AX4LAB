import json
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

import pytest

from integrations.cosmos_reason2 import observations
from integrations.cosmos_reason2.engine import parse_answer
from integrations.cosmos_reason2.server import Busy, Service, make_server


def test_only_completed_final_answer_can_assert_held():
    answer = '{"state":"held","evidence":["between fingers"],"limitations":["no force sensor"]}'
    assert parse_answer('<think>draft</think><answer>' + answer + '</answer>')['state'] == 'held'
    with pytest.raises(ValueError):
        parse_answer('<think>' + answer)
    with pytest.raises(ValueError):
        parse_answer('{"state":"held"}')


def test_reason1_single_evidence_is_normalized_without_changing_verdict():
    value = parse_answer('```json\n{"state":"empty","evidence":"No object between the fingers."}\n```')
    assert value == {'state': 'empty', 'evidence': ['No object between the fingers.'], 'limitations': []}


@pytest.mark.parametrize('payload', [
    {'source': {'kind': 'isaac_camera', 'camera': 'right_wrist'}},
    {'target': 'physical', 'source': {'kind': 'isaac_camera', 'camera': 'right_wrist'}},
    {'target': 'isaac', 'source': {'kind': 'isaac_camera', 'camera': 'other'}},
    {'target': 'physical', 'source': {'kind': 'capture', 'camera': 'right_wrist', 'directory': '/etc'}},
])
def test_invalid_sources_fail_before_camera_or_inference(payload):
    with pytest.raises(ValueError):
        observations.validate_request(payload)


def test_saved_isaac_frame_cannot_be_reported_as_physical(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(observations, 'ROOT', tmp_path)
    capture = tmp_path / '.runtime/capture'
    capture.mkdir(parents=True)
    Image.new('RGB', (32, 32)).save(capture / 'color.png')
    meta = {'simulation': True, 'received_at': time.time()-100,
            'frame_id': 'isaac_right_wrist_optical_frame'}
    (capture / 'metadata.json').write_text(json.dumps(meta))
    request = {'target': 'physical', 'source': {'kind': 'capture',
               'camera': 'right_wrist', 'directory': str(capture)}}
    with pytest.raises(ValueError, match='target'):
        observations.observe(request, tmp_path / 'out')
    request['target'] = 'isaac'
    _, evidence = observations.observe(request, tmp_path / 'out')
    assert evidence['mode'] == 'recorded_capture'
    assert evidence['age_at_request_s'] >= 100


def test_jobs_are_serial_and_results_stay_on_their_target(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    class Engine:
        model = None
        def assess(self, *args):
            entered.set()
            assert release.wait(3)
            return {'assessment': {'state': 'uncertain'}}
        def unload(self):
            pass
    monkeypatch.setattr('integrations.cosmos_reason2.server.observe', lambda *a: ('image', {}))
    service = Service(tmp_path, Engine(), lambda *args: True)
    request = {'target': 'isaac', 'source': {'kind': 'isaac_camera', 'camera': 'front'}}
    job = service.submit(request)
    assert entered.wait(2)
    try:
        with pytest.raises(Busy):
            service.submit(request)
        with pytest.raises(Busy):
            service.unload()
        with pytest.raises(ValueError):
            service.get(job['id'], 'physical')
    finally:
        release.set()
    deadline = time.monotonic() + 3
    while service.active and time.monotonic() < deadline:
        time.sleep(.01)
    result = service.get(job['id'], 'isaac')
    assert result['status'] == 'SUCCEEDED'
    assert result['motion_authorized'] is False


def test_http_auth_and_download_status_are_honest(tmp_path):
    service = Service(tmp_path, ready=lambda *args: False)
    server = make_server(('127.0.0.1', 0), service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:' + str(server.server_port)
    try:
        with urllib.request.urlopen(base + '/api/reason/status') as response:
            assert json.load(response)['weights_ready'] is False
        body = json.dumps({'source': {'kind': 'isaac_camera', 'camera': 'front'}}).encode()
        req = urllib.request.Request(base + '/api/reason/assess', data=body,
                                     headers={'X-AX4LAB-Target': 'isaac'})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        assert error.value.code == 403
        with urllib.request.urlopen(base + '/api/session') as response:
            req.add_header('X-Rebot-Token', json.load(response)['token'])
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        assert error.value.code == 503
        assert not service.active
    finally:
        server.shutdown()
        server.server_close()


def test_reason1_cache_does_not_silently_replace_missing_reason2(tmp_path):
    service = Service(tmp_path, ready=lambda profile: profile == 'reason1')
    status = service.status()
    assert status['models']['reason1']['weights_ready'] is True
    assert status['weights_ready'] is False
    with pytest.raises(RuntimeError, match='reason2'):
        service.submit({'target': 'isaac', 'source': {'kind': 'isaac_camera', 'camera': 'front'}})
    assert service.active is None


def test_reason_gateway_does_not_dispatch_a_robot_task(tmp_path, monkeypatch):
    from rebot_tasks.target_gateway import TargetRouter
    called = []
    def no_robot(*args):
        raise AssertionError('Robot executor must not be called for reasoning')
    monkeypatch.setattr('rebot_tasks.reason_client.reason_request', lambda *args: called.append(args) or {'ok': True})
    router = TargetRouter(no_robot, tmp_path)
    assert router.dispatch('isaac', 'GET', '/api/reason/status') == {'ok': True}
    assert called == [('isaac', 'GET', '/api/reason/status', None)]


def test_failed_initial_save_does_not_wedge_future_requests(tmp_path, monkeypatch):
    service = Service(tmp_path, ready=lambda *a: True)
    def broken(*a):raise OSError('disk full')
    monkeypatch.setattr(service,'save',broken)
    with pytest.raises(OSError):
        service.submit({'target':'isaac','source':{'kind':'isaac_camera','camera':'front'}})
    assert service.active is None
    assert service.lock.acquire(blocking=False)
    service.lock.release()


def test_failed_terminal_save_releases_worker_lock(tmp_path, monkeypatch):
    class Engine:
        model = None
        def assess(self,*a):return {'assessment':{'state':'uncertain'}}
        def unload(self):pass
    service = Service(tmp_path,engine=Engine(),ready=lambda *a:True)
    monkeypatch.setattr('integrations.cosmos_reason2.server.observe',lambda *a:('image',{}))
    def broken(*a):raise OSError('disk full')
    monkeypatch.setattr(service,'save',broken)
    service.lock.acquire()
    service.active='test'
    service.work({'target':'isaac'},{'id':'test','created_at':time.time()})
    assert service.active is None
    assert service.lock.acquire(blocking=False)
    service.lock.release()
