import json
from types import SimpleNamespace

import pytest

from rebot_tasks import cli, gateway_control
import rviz_mtc_browser as browser


@pytest.fixture
def console(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    monkeypatch.setattr(cli, 'DATA', tmp_path / '.runtime/task-console')
    cli.DATA.mkdir(parents=True)
    tasks = cli.DATA / 'tasks'
    tasks.mkdir()
    (tasks / 'saved.json').write_text('{"revision":42,"task":{"id":"saved"}}')
    monkeypatch.setattr(gateway_control, 'start', lambda: False)
    monkeypatch.setattr(browser, 'ensure_gateway_running', lambda: False)
    monkeypatch.setattr(browser, 'editor_ready', lambda: True)
    monkeypatch.setattr(browser.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected external process'))
    monkeypatch.setattr(cli, 'request', lambda path: {'backend': {'connected': True, 'ready': False}})
    monkeypatch.setattr(cli.time, 'sleep', lambda seconds: None)
    state = {
        'Id': 'old-container', 'Image': 'sha256:old',
        'Config': {'Labels': {'rebot.tasks': '1'},
                   'Env': ['REBOT_TASKS_MODE=planning', 'ROS_DOMAIN_ID=73']},
        'State': {'Running': False},
        'Mounts': [
            {'Type': 'bind', 'Source': str(tmp_path), 'Destination': '/workspace', 'RW': False},
            {'Type': 'bind', 'Source': str(cli.DATA), 'Destination': '/data', 'RW': True},
        ],
    }
    calls = []
    def docker(*args, **kwargs):
        calls.append(args)
        if args == ('inspect', cli.CONTAINER):
            return SimpleNamespace(returncode=0, stdout=json.dumps([state]), stderr='')
        if args[:2] == ('image', 'inspect'):
            return SimpleNamespace(returncode=0, stdout='[{"Id":"sha256:current"}]', stderr='')
        if args[0] == 'rm': state['Id'] = None
        if args[0] == 'run':
            state['Id'] = 'new-container'
            state['Image'] = 'sha256:current'
            state['State']['Running'] = True
        if args[0] == 'stop': state['State']['Running'] = False
        return SimpleNamespace(returncode=0, stdout='true', stderr='')
    monkeypatch.setattr(cli, 'docker', docker)
    return SimpleNamespace(state=state, calls=calls, saved=tasks / 'saved.json')


def test_stopped_editor_is_recreated_from_current_image_and_preserves_saved_data(console):
    before = console.saved.read_bytes()
    result = browser.ensure_editor_running(planning=True)
    assert result == {'started': True, 'mode': 'planning', 'ros_domain': 73, 'gateway_started': False}
    assert console.state['Image'] == 'sha256:current'
    run, = [c for c in console.calls if c[0] == 'run']
    assert run[-1] == 'rebot-tasks:jazzy'
    assert f'{cli.DATA}:/data' in run
    assert 'REBOT_TASKS_MODE=planning' in run and 'ROS_DOMAIN_ID=73' in run
    assert console.saved.read_bytes() == before
    assert ('start', cli.CONTAINER) not in console.calls


def test_standalone_editor_preserves_saved_simulation_mode_and_domain(console):
    console.state['Config']['Env'] = ['REBOT_TASKS_MODE=simulation', 'ROS_DOMAIN_ID=178']
    console.state['Mounts'] = console.state['Mounts'][1:]
    result = browser.ensure_editor_running()
    assert result == {'started': True, 'mode': 'simulation', 'ros_domain': 178, 'gateway_started': False}
    run, = [c for c in console.calls if c[0] == 'run']
    assert 'REBOT_TASKS_MODE=simulation' in run and 'ROS_DOMAIN_ID=178' in run


@pytest.mark.parametrize('mode,domain', [('simulation', 178), ('planning', 91)])
def test_planning_editor_refuses_saved_other_environment_without_mutation(console, mode, domain):
    console.state['Config']['Env'] = [f'REBOT_TASKS_MODE={mode}', f'ROS_DOMAIN_ID={domain}']
    with pytest.raises(RuntimeError, match='mode|domain|environment'):
        browser.ensure_editor_running(planning=True)
    assert all(c[0] == 'inspect' for c in console.calls)


def test_running_console_is_reused_without_replacing_image(console):
    console.state['State']['Running'] = True
    result = browser.ensure_editor_running(planning=True)
    assert result['started'] is False
    assert console.state['Image'] == 'sha256:old'
    assert all(c[0] == 'inspect' for c in console.calls)


@pytest.mark.parametrize('bad', ['label', 'workspace', 'data', 'data_readonly', 'workspace_label'])
def test_editor_rejects_unrelated_container_even_when_http_is_ready(console, bad):
    console.state['State']['Running'] = True
    if bad == 'label': console.state['Config']['Labels']['rebot.tasks'] = '0'
    elif bad == 'workspace': console.state['Mounts'][0]['Source'] = '/other-workspace'
    elif bad == 'data': console.state['Mounts'][1]['Source'] = '/other-data'
    elif bad == 'data_readonly': console.state['Mounts'][1]['RW'] = False
    else: console.state['Config']['Labels']['rebot.tasks.workspace'] = '/other-workspace'
    with pytest.raises(RuntimeError): browser.ensure_editor_running()
    assert all(c[0] == 'inspect' for c in console.calls)


def test_absent_editor_uses_existing_physical_planning_graph(console, monkeypatch):
    real_fake = cli.docker
    def absent(*args, **kwargs):
        if args == ('inspect', cli.CONTAINER):
            return SimpleNamespace(returncode=1, stdout='', stderr='No such object: rebot-task-console')
        return real_fake(*args, **kwargs)
    monkeypatch.setattr(cli, 'docker', absent)
    result = browser.ensure_editor_running(planning=True)
    assert result['mode'] == 'planning'
    run, = [c for c in console.calls if c[0] == 'run']
    assert '--network' in run and 'host' in run
    assert not any('rebot-planning' in c for c in console.calls)


def test_running_disconnected_console_is_not_reported_ready_or_replaced(console, monkeypatch):
    console.state['State']['Running'] = True
    monkeypatch.setattr(cli, 'request', lambda path: {'backend': {'connected': False}})
    with pytest.raises(RuntimeError, match='connected'):
        browser.ensure_editor_running(planning=True)
    assert not any(c[0] in ('run', 'rm', 'start', 'stop') for c in console.calls)


def test_stop_editor_uses_graceful_container_shutdown_and_is_idempotent(console):
    console.state['State']['Running'] = True
    assert browser.stop_editor() is True
    assert browser.stop_editor() is False
    assert [c for c in console.calls if c[0] == 'stop'] == [('stop', '--time', '45', cli.CONTAINER)]


def test_stop_editor_preserves_simulation_console(console):
    console.state['State']['Running'] = True
    console.state['Config']['Env'] = ['REBOT_TASKS_MODE=simulation', 'ROS_DOMAIN_ID=178']
    console.state['Mounts'] = console.state['Mounts'][1:]
    assert browser.stop_editor() is False
    assert all(c[0] == 'inspect' for c in console.calls)


def test_failed_new_console_start_is_gracefully_stopped_without_deleting_data(console, monkeypatch):
    before = console.saved.read_bytes()
    monkeypatch.setattr(cli, 'request', lambda path: {'backend': {'connected': False}})
    with pytest.raises(RuntimeError, match='connected'):
        browser.ensure_editor_running(planning=True)
    assert console.state['State']['Running'] is False
    assert console.saved.read_bytes() == before
    assert ('stop', '--time', '45', cli.CONTAINER) in console.calls


def test_editor_failure_cleans_up_only_gateway_it_started(console, monkeypatch):
    monkeypatch.setattr(browser, 'ensure_gateway_running', lambda: True)
    stopped = []
    monkeypatch.setattr(browser, 'stop_gateway', lambda: stopped.append(True))
    console.state['Config']['Labels']['rebot.tasks'] = '0'
    with pytest.raises(RuntimeError): browser.ensure_editor_running(planning=True)
    assert stopped == [True]
