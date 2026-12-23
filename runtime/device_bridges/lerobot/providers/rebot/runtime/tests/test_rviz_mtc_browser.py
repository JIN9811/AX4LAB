import io
import json
from types import SimpleNamespace

import pytest

import rviz_mtc_browser as browser


@pytest.mark.parametrize('connected,ready', [(True, False), (False, False)])
def test_editor_requires_connected_backend_but_not_torque(monkeypatch, connected, ready):
    def fetch(request, **kwargs):
        assert request.full_url == 'http://127.0.0.1:8787/api/status'
        assert request.get_header('X-ax4lab-target') == 'physical'
        response = io.BytesIO(json.dumps({'backend': {'connected': connected, 'ready': ready}}).encode())
        response.status = 200
        return response
    monkeypatch.setattr(browser, 'urlopen', fetch)
    assert browser.editor_ready() is connected


def test_open_restores_editor_before_browser_without_saving(monkeypatch):
    calls = []
    monkeypatch.setattr(browser, 'ensure_editor_running', lambda: calls.append('editor'))
    monkeypatch.setattr(browser.subprocess, 'Popen', lambda args: calls.append(args))
    def workspace(url, **kwargs):
        assert url == 'http://127.0.0.1:7861/manipulation/tasks/'
        response = io.BytesIO(b'<script>globalThis.__REBOT_CONSOLE__={}</script>')
        response.status = 200
        return response
    monkeypatch.setattr(browser, 'urlopen', workspace)
    browser.open_editor()
    assert calls == ['editor', ['xdg-open', 'http://127.0.0.1:7861/manipulation/tasks/']]


def test_standalone_editor_preserves_the_open_task_when_ax4lab_is_offline(monkeypatch):
    def offline(*args, **kwargs):
        raise ConnectionRefusedError()
    monkeypatch.setattr(browser, 'urlopen', offline)
    assert browser.editor_url() == 'http://127.0.0.1:8787/'


def test_failed_start_does_not_open_unavailable_page(monkeypatch):
    def fail(): raise RuntimeError('backend disconnected')
    monkeypatch.setattr(browser, 'ensure_editor_running', fail)
    monkeypatch.setattr(browser.subprocess, 'Popen', lambda *a: pytest.fail('Unavailable editor opened'))
    with pytest.raises(RuntimeError, match='disconnected'):
        browser.open_editor()


def test_stop_closes_only_workspace_unit_and_removes_socket_after_success(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, 'ROOT', tmp_path)
    runtime = tmp_path / '.runtime'
    runtime.mkdir()
    endpoint = runtime / 'mtc-browser.sock'
    endpoint.touch()
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout='')
    monkeypatch.setattr(browser.subprocess, 'run', run)
    browser.stop()
    browser.stop()
    assert not endpoint.exists()
    assert all(c[:3] == ['systemctl', '--user', 'stop'] for c in calls)
    assert all(c[3].startswith('rebot-rviz-mtc-browser-') for c in calls)


def test_failed_browser_stop_preserves_socket_for_retry(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, 'ROOT', tmp_path)
    runtime = tmp_path / '.runtime'
    runtime.mkdir()
    endpoint = runtime / 'mtc-browser.sock'
    endpoint.touch()
    monkeypatch.setattr(browser.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout='', stderr='failed'))
    with pytest.raises(RuntimeError): browser.stop()
    assert endpoint.exists()


def test_browser_start_waits_for_bound_socket_and_reuses_active_service(monkeypatch):
    import socket
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix='mtc-browser-') as temporary, socket.socket(socket.AF_UNIX) as server:
        root = Path(temporary)
        (root / '.runtime').mkdir()
        monkeypatch.setattr(browser, 'ROOT', root)
        calls = []
        active = False
        def run(args, **kwargs):
            nonlocal active
            calls.append(args)
            if args[0] == 'systemd-run':
                active = True
                server.bind(str(root / '.runtime/mtc-browser.sock'))
                server.listen()
            return SimpleNamespace(returncode=0 if active else 3, stdout='', stderr='')
        monkeypatch.setattr(browser.subprocess, 'run', run)
        assert browser.start() is True
        assert browser.start() is False
        assert len([c for c in calls if c[0] == 'systemd-run']) == 1


def test_browser_start_without_socket_fails_and_cleans_new_service(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, 'ROOT', tmp_path)
    monkeypatch.setattr(browser, 'START_TIMEOUT', 0., raising=False)
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=3 if 'is-active' in args else 0, stdout='', stderr='')
    monkeypatch.setattr(browser.subprocess, 'run', run)
    with pytest.raises(RuntimeError, match='browser|socket'): browser.start()
    assert any(c[:3] == ['systemctl', '--user', 'stop'] for c in calls)
