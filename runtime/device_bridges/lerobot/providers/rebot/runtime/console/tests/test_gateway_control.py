import io
import json
import os
import socket
import subprocess
import time
from pathlib import Path

import pytest

from rebot_tasks import gateway_control as control


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    state = tmp_path / 'state'
    state.mkdir()
    monkeypatch.setattr(control, 'STATE', state)
    monkeypatch.setattr(control, 'PID', state / 'pid')
    monkeypatch.setattr(control, 'START_TIMEOUT', .25, raising=False)
    monkeypatch.setattr(control, 'STOP_TIMEOUT', 1., raising=False)
    return state


@pytest.mark.parametrize('payload', [{'token': 'valid'}, {}, {'token': ''}, ['not-a-session']])
def test_gateway_readiness_requires_session_response(monkeypatch, payload):
    def fetch(*args, **kwargs):
        response = io.BytesIO(json.dumps(payload).encode())
        response.status = 200
        return response
    monkeypatch.setattr(control, 'urlopen', fetch)
    assert control.ready() is (payload == {'token': 'valid'})


def fake_process(monkeypatch, tmp_path, isolated, *, start_time='999', command=None, cwd=None, state='S'):
    proc = tmp_path / 'proc'
    process = proc / '321'
    process.mkdir(parents=True)
    (process / 'cmdline').write_bytes(command or b'python\0-m\0rebot_tasks.target_gateway\0')
    fields = [state] + ['0'] * 18 + [start_time] + ['0'] * 10
    (process / 'stat').write_text('321 (python gateway) ' + ' '.join(fields))
    (process / 'cwd').symlink_to(cwd or control.ROOT / 'console', target_is_directory=True)
    monkeypatch.setattr(control, 'PROC', proc, raising=False)
    control.PID.write_text(json.dumps({'pid': 321, 'start_time': '999', 'workspace': str(control.ROOT.resolve())}))
    return process


@pytest.mark.parametrize('change', ['none', 'start_time', 'command', 'trailing_module', 'cwd', 'zombie'])
def test_owned_pid_rejects_reused_pid_unrelated_command_and_other_workspace(monkeypatch, tmp_path, isolated, change):
    fake_process(monkeypatch, tmp_path, isolated,
                 start_time='1000' if change == 'start_time' else '999',
                 command=(b'python\0-c\0print("rebot_tasks.target_gateway")\0' if change == 'command'
                          else b'python\0-c\0pass\0-m\0rebot_tasks.target_gateway\0' if change == 'trailing_module' else None),
                 cwd=tmp_path if change == 'cwd' else None,
                 state='Z' if change == 'zombie' else 'S')
    assert control.owned_pid() == (321 if change == 'none' else None)


def test_alive_owned_gateway_must_still_be_http_ready(monkeypatch, isolated):
    monkeypatch.setattr(control, 'owned_pid', lambda: os.getpid())
    monkeypatch.setattr(control, 'ready', lambda: False, raising=False)
    monkeypatch.setattr(control.subprocess, 'Popen', lambda *a, **kw: pytest.fail('must not replace existing gateway'))
    with pytest.raises(RuntimeError, match='gateway|Gateway'):
        control.start()


def test_existing_unowned_healthy_gateway_is_reused_without_taking_ownership(monkeypatch, isolated):
    monkeypatch.setattr(control, 'ready', lambda: True, raising=False)
    monkeypatch.setattr(control.subprocess, 'Popen', lambda *a, **kw: pytest.fail('must not replace shared gateway'))
    assert control.start() is False
    assert not control.PID.exists()


def test_stop_does_not_signal_reused_pid(monkeypatch, tmp_path, isolated):
    fake_process(monkeypatch, tmp_path, isolated, start_time='1000')
    monkeypatch.setattr(control.os, 'kill', lambda *a: pytest.fail('unowned PID signaled'))
    assert control.stop() is False
    assert not control.PID.exists()


@pytest.fixture
def temporary_gateway(monkeypatch, isolated):
    # Only this temporary loopback service is launched; no robot/container calls.
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    monkeypatch.setattr(control, 'SESSION_URL', f'http://127.0.0.1:{port}/api/session', raising=False)
    monkeypatch.setattr(control, 'START_TIMEOUT', 3., raising=False)
    original_popen = subprocess.Popen
    children = []
    def launch(command, **kwargs):
        child = original_popen([*command, '--port', str(port), '--state', str(isolated / 'routes')], **kwargs)
        children.append(child)
        return child
    monkeypatch.setattr(control.subprocess, 'Popen', launch)
    yield children
    for process in children:
        if process.poll() is None: process.terminate()
        try: process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def test_temporary_gateway_start_reuse_stop_is_idempotent(isolated, temporary_gateway):
    assert control.start() is True
    pid = control.owned_pid()
    assert pid and control.ready()
    identity = json.loads(control.PID.read_text())
    assert identity['pid'] == pid and identity['start_time']
    assert control.start() is False
    assert len(temporary_gateway) == 1
    assert control.stop() is True
    assert control.stop() is False
    assert not control.PID.exists()
    assert not control.ready()


def test_failed_temporary_gateway_start_reaps_child_and_clears_identity(monkeypatch, isolated, temporary_gateway):
    monkeypatch.setattr(control, 'START_TIMEOUT', .2, raising=False)
    monkeypatch.setattr(control, 'ready', lambda: False, raising=False)
    with pytest.raises(RuntimeError, match='gateway|Gateway'):
        control.start()
    assert len(temporary_gateway) == 1
    assert temporary_gateway[0].poll() is not None
    assert not control.PID.exists()
