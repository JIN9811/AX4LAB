from types import SimpleNamespace

import planning_services as services
import pytest

@pytest.fixture(autouse=True)
def isolate_processes(monkeypatch):
    monkeypatch.setattr(services, 'scene_running', lambda: False)
    monkeypatch.setattr(services, 'service_identity', lambda *a: None)



def test_rviz_start_prepares_scene_and_editor_without_motor_commands(tmp_path, monkeypatch):
    calls = []
    monkeypatch.delenv('AX4LAB_WORKCELL', raising=False)
    monkeypatch.setattr(services.subprocess, 'run', lambda args, **kw: calls.append(args) or SimpleNamespace(stdout='ready'))
    monkeypatch.setattr(services, 'ensure_editor_running', lambda **kw: calls.append('editor'))
    assert services.ensure_services(tmp_path/'robot') == []
    assert calls == [[services.sys.executable, str(tmp_path/'ax4lab-workcell/scene_cli.py'), 'start'], 'editor']


def test_scene_failure_still_prepares_editor_and_reports_problem(tmp_path, monkeypatch):
    calls = []
    def failed(*a, **k):
        raise OSError('scene unavailable')
    monkeypatch.setattr(services.subprocess, 'run', failed)
    monkeypatch.setattr(services, 'ensure_editor_running', lambda **kw: calls.append('editor'))
    messages = services.ensure_services(tmp_path)
    assert calls == ['editor']
    assert len(messages) == 1 and 'scene unavailable' in messages[0]
