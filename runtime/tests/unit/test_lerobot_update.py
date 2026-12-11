"""Release staging/rollback and CLI compatibility without hardware or networking."""
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

from device_bridges.lerobot.bridge import LeRobotBridgeConfig
from scripts.lerobot_runtime_compat import rollout_arguments


def updater():
    path = Path(__file__).parents[2] / 'device_bridges/lerobot/providers/rebot/setup/lerobot_update.py'
    spec = importlib.util.spec_from_file_location('lerobot_update', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_one_environment_default_and_explicit_override():
    cfg = LeRobotBridgeConfig.from_config({'conda_env_name': 'shared', 'source_root': '/sources/lerobot'})
    assert (cfg.pi05_conda_env_name, cfg.xvla_conda_env_name, cfg.smolvla_conda_env_name) == ('shared',) * 3
    assert cfg.pi05_repo_root == Path('/sources/lerobot')
    cfg = LeRobotBridgeConfig.from_config({'conda_env_name': 'shared', 'pi05_conda_env_name': 'custom'})
    assert cfg.pi05_conda_env_name == 'custom'


def test_rollout_preserves_rtc_queue_rate_and_episodic_recording():
    args = rollout_arguments(['--rtc.enabled=true', '--rtc.execution_horizon=20',
        '--action_queue_size_to_get_new_actions=30', '--fps=15', '--duration=60'])
    assert '--inference.rtc.execution_horizon=20' in args
    assert '--inference.queue_threshold=30' in args and '--fps=15' in args
    assert '--inference.type=rtc' in args and '--return_to_initial_position=false' in args
    args = rollout_arguments(['--dataset.repo_id=local/eval', '--dataset.fps=15', '--dataset.num_episodes=3'])
    assert '--strategy.type=episodic' in args and '--fps=15' in args
    assert '--dataset.num_episodes=3' in args


def test_failed_patch_does_not_clone_or_modify_active_environment(tmp_path, monkeypatch):
    m = updater()
    source, prefix = tmp_path/'active-source', tmp_path/'active-env'
    source.mkdir(); prefix.mkdir()
    (source/'keep').write_text('calibration-free source')
    profile = tmp_path/'profile.json'
    profile.write_text(json.dumps({'paths': {'REBOT_LEROBOT_ROOT': str(source)},
        'lerobot_environment': {'prefix':str(prefix), 'conda_executable':'conda', 'update_root':str(tmp_path/'updates')}}))
    monkeypatch.setattr(m, 'require_idle', lambda _: None)
    calls = []
    def run(argv, *args, **kwargs):
        calls.append(argv)
        if 'apply' in argv:
            raise subprocess.CalledProcessError(1, argv)
        return 'upstream-commit' if kwargs.get('capture') else None
    monkeypatch.setattr(m, 'run', run)
    with pytest.raises(subprocess.CalledProcessError):
        m.prepare(profile, 'v0.7.2')
    assert not any('conda' in args for args in calls)
    assert (source/'keep').read_text() == 'calibration-free source'
    assert prefix.is_dir() and not prefix.is_symlink()


def test_apply_and_rollback_preserve_previous_trees(tmp_path, monkeypatch):
    m = updater()
    source, prefix = tmp_path/'active-source', tmp_path/'active-env'
    source.mkdir(); prefix.mkdir()
    (source/'old').write_text('source'); (prefix/'old').write_text('environment')
    state = tmp_path/'updates'; candidate = state/'candidate'; candidate.mkdir(parents=True)
    next_source, next_prefix = candidate/'source', candidate/'environment'
    next_source.mkdir(); next_prefix.mkdir()
    patch = tmp_path/'patch'; patch.write_text('old patch\n')
    manifest = tmp_path/'manifest'; manifest.write_text('{"lerobot":{"version":"0.7.1"}}')
    monkeypatch.setattr(m, 'PATCH', patch); monkeypatch.setattr(m, 'MANIFEST', manifest)
    profile = tmp_path/'profile.json'
    profile.write_text(json.dumps({'paths': {'REBOT_LEROBOT_ROOT': str(source)},
        'lerobot_environment': {'prefix':str(prefix), 'conda_executable':'conda', 'update_root':str(state)}}))
    record = {'ready':True, 'active_source':str(source), 'active_prefix':str(prefix),
        'source':str(next_source), 'prefix':str(next_prefix), 'version':'v0.7.2',
        'patched_commit':'patched', 'upstream_commit':'upstream', 'log':str(candidate/'log')}
    receipt = candidate/'candidate.json'; receipt.write_text(json.dumps(record))
    (candidate/'applied.patch').write_text('new patch\n')
    monkeypatch.setattr(m, 'require_idle', lambda _: None)
    monkeypatch.setattr(m, 'run', lambda argv, *a, **kw: '' if 'status' in argv else 'patched')
    m.apply(profile, receipt)
    assert prefix.resolve() == next_prefix and source.resolve() == next_source
    m.rollback(profile, receipt)
    assert (prefix/'old').read_text() == 'environment'
    assert (source/'old').read_text() == 'source'
    assert patch.read_text() == 'old patch\n'
    assert next_source.exists() and next_prefix.exists()


def test_active_environment_cannot_be_switched(monkeypatch):
    m = updater()
    monkeypatch.setattr(m, 'active_processes', lambda _: [123])
    with pytest.raises(RuntimeError, match='Stop their session'):
        m.require_idle(Path('/environment'))


def test_failed_link_replacement_restores_original_directory(tmp_path, monkeypatch):
    m = updater()
    active = tmp_path / 'active'
    active.mkdir()
    (active / 'keep').write_text('original')
    def fail_replace(*args):
        raise OSError('replacement failed')
    monkeypatch.setattr(m.os, 'replace', fail_replace)
    with pytest.raises(OSError, match='replacement failed'):
        m.switch_link(active, tmp_path / 'candidate', '-backup')
    assert not active.is_symlink()
    assert (active / 'keep').read_text() == 'original'
    assert not list(tmp_path.glob('*.next-*'))
