import json
from types import SimpleNamespace as NS

import pytest
import wrist_capture_session as cameras


class Worker:
    def __init__(self, command, log):
        self.command = command
        self.replies = 0
        self.requests = []
        self.socket = NS(sendall=lambda data:self.requests.append(json.loads(data)),
                         shutdown=lambda mode:None)
        self.process = NS(wait=lambda timeout:None)
        self.closes = 0
        self.error = None

    def reply(self, deadline, canceled):
        self.replies += 1
        if self.error:
            raise self.error

    def close(self):
        self.closes += 1


def session(tmp_path, monkeypatch):
    monkeypatch.setattr(cameras, 'Worker', Worker)
    return cameras.WristCaptureSession('python', ('right','left'), tmp_path/'worker.log')


def test_warm_once_per_wrist_and_reuse_that_wrist_worker(tmp_path, monkeypatch):
    wrist = session(tmp_path, monkeypatch)
    wrist.wait_ready('right', lambda:False)
    wrist.capture('right', ['--side','right'], 3, lambda:False)
    wrist.capture('left', ['--side','left'], 3, lambda:False)
    for side, camera in wrist.cameras.items():
        assert camera.worker.command[-2:] == ['--warm',side]
        assert camera.worker.replies == 2
        assert [r['argv'][1] for r in camera.worker.requests] == [side]
    wrist.close()
    wrist.close()
    assert all(camera.worker.closes == 1 for camera in wrist.cameras.values())


def test_transport_failure_cannot_reuse_a_pending_reply(tmp_path, monkeypatch):
    wrist = session(tmp_path, monkeypatch)
    wrist.wait_ready('right', lambda:False)
    right = wrist.cameras['right'].worker
    right.error = TimeoutError('worker timed out')
    with pytest.raises(RuntimeError, match='D405 right capture'):
        wrist.capture('right', ['--side','right'], 3, lambda:False)
    wrist.capture('left', ['--side','left'], 3, lambda:False)
    assert len(right.requests) == 1
    assert right.closes == 1
    assert len(wrist.cameras['left'].worker.requests) == 1
    wrist.close()



def test_preplanning_can_outlast_camera_startup_deadline(tmp_path, monkeypatch):
    wrist = session(tmp_path, monkeypatch)
    right = wrist.cameras['right']
    monkeypatch.setattr(cameras.time, 'monotonic', lambda:right.start_deadline+10)
    def read_queued_reply(deadline, canceled):
        assert deadline > cameras.time.monotonic()
    right.worker.reply = read_queued_reply
    wrist.wait_ready('right', lambda:False)
    assert right.ready
    wrist.close()


def test_task_releases_only_its_temporary_camera(tmp_path, monkeypatch):
    monkeypatch.setattr(cameras, 'Worker', Worker)
    resident = cameras.WristCamera('python', 'left', tmp_path/'worker.log')
    task = cameras.WristCaptureSession('python', ('left', 'right'), tmp_path/'worker.log',
                                      resident={'left': resident})
    assert task.cameras['left'] is resident
    task.close()
    assert resident.worker.closes == 0
    assert task.cameras['right'].worker.closes == 1
    resident.close()
