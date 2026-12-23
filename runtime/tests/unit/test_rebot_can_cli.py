"""Exercise the generated launcher against stand-in scripts, never real devices."""
import json
from pathlib import Path

import pytest

from test_ax4lab_launcher import cli
from test_portable_bootstrap import RUNTIME, checkout as checkout, run


@pytest.fixture
def active(checkout, tmp_path):
    root, env = checkout
    (root / 'runtime/device_bridges').symlink_to(RUNTIME / 'device_bridges')
    profile = tmp_path / 'profile.json'
    active = tmp_path / 'external runtime'
    profile.write_text(json.dumps({'paths': {'REBOT_RUNTIME_ROOT': str(active)}}))
    env.pop('REBOT_RUNTIME_ROOT', None)
    env['AX4LAB_REBOT_PROFILE'] = str(profile)
    installed = run(checkout, 'install_cli.sh')
    assert installed.returncode == 0, installed.stderr
    return active


def test_launcher_passes_all_six_commands_to_active_runtime(checkout, active):
    scripts = {'vr': 'tools/physical.py', 'planning': 'tools/planning.py',
               'tasks': 'console/rebot-tasks', 'grasp': 'tools/grasp_search_cli.py',
               'objects': 'tools/object_tasks.py', 'reorient': 'tools/reorient.py'}
    commands = {}
    for name, path in scripts.items():
        script = active / path
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text('import json,sys\nprint(json.dumps(sys.argv))\nsys.exit(17)\n')
        result = cli(checkout, 'rebot', name, 'status', '--label', 'test * $x')
        if result.returncode == 17:
            commands[name] = json.loads(result.stdout)
    assert len(commands) == 6, result.stderr
    for name, path in scripts.items():
        assert commands[name] == [str(active / path), 'status', '--label', 'test * $x']
        alias = cli(checkout, 'rebot', 'rebot-' + name, '--help')
        assert alias.returncode == 17
        assert json.loads(alias.stdout) == [str(active / path), '--help']


def test_launcher_rejects_unknown_paths_and_symlink_escape(checkout, active):
    script = active.parent / 'other.py'
    script.write_text('raise SystemExit(17)')
    (active / 'tools').mkdir(parents=True)
    (active / 'tools/physical.py').symlink_to(script)
    for command in [['vr'], [str(script)], ['../other.py']]:
        result = cli(checkout, 'rebot', *command)
        assert result.returncode in (1, 2), result.stderr
        assert 'ax4lab rebot' in result.stderr
        assert 'Traceback' not in result.stderr


def test_can_subcommands_are_distinct_and_only_on_requires_ready(monkeypatch, capsys):
    from device_bridges.lerobot.providers.rebot import cli as rebot

    status = {'pair': {}, 'adapters': [], 'provisioned': False, 'ready': False, 'error': ''}

    class OfflineProvider:
        def can_status(self):
            return status

        def can_save(self, pair):
            return {**status, 'pair': pair}

        def can_on(self):
            return {**status, 'error': 'not provisioned'}

    monkeypatch.setattr(rebot, 'RebotProvider', OfflineProvider)
    for command in [['down'], ['on', '--force'], ['register', '--right', 'R1']]:
        with pytest.raises(SystemExit) as error:
            rebot.main(['can', *command])
        assert error.value.code == 2
    capsys.readouterr()
    assert rebot.main(['can', 'status']) == 0
    logs = capsys.readouterr()
    assert json.loads(logs.out) == status
    assert 'install_rebot_can.sh' in logs.err
    assert rebot.main(['can', 'register', '--right', 'R1', '--left', 'L1']) == 0
    assert json.loads(capsys.readouterr().out)['pair'] == {'left': 'L1', 'right': 'R1'}
    assert rebot.main(['can', 'on']) == 1
    assert json.loads(capsys.readouterr().out)['error'] == 'not provisioned'
    status.update(provisioned=True, ready=True)
    monkeypatch.setattr(OfflineProvider, 'can_on', OfflineProvider.can_status)
    assert rebot.main(['can', 'on']) == 0
    assert capsys.readouterr().err == ''

    def reject(self):
        raise ValueError('adapter missing')

    monkeypatch.setattr(OfflineProvider, 'can_on', reject)
    assert rebot.main(['can', 'on']) == 1
    assert 'adapter missing' in capsys.readouterr().err
