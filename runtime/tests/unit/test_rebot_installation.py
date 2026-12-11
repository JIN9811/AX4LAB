"""Offline migration must preserve state and reject stale runtime mounts."""
import importlib.util
import json
from pathlib import Path

import pytest


def installer():
    source = Path(__file__).parents[2] / 'device_bridges/lerobot/providers/rebot/setup/install.py'
    spec = importlib.util.spec_from_file_location('rebot_install', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runtime_state_is_real_and_fresh_install_does_not_self_link(tmp_path):
    module = installer()
    old, new = tmp_path / 'old', tmp_path / 'new'
    (old / '.runtime/task-console').mkdir(parents=True)
    (old / '.runtime/task-console/task.json').write_text('{"revision":12}')
    new.mkdir()
    module.seed_runtime_state(old, new)
    assert not (new / '.runtime').is_symlink()
    assert (new / '.runtime/task-console/task.json').read_text() == '{"revision":12}'
    fresh = tmp_path / 'fresh'; fresh.mkdir()
    module.seed_runtime_state(fresh, fresh)
    assert (fresh / '.runtime').is_dir() and not (fresh / '.runtime').is_symlink()


def test_stopped_container_cannot_retain_old_workspace(tmp_path):
    module = installer()
    row = {'Name':'/rebot-planning','Mounts':[{'Destination':'/workspace','Source':str(tmp_path/'old')}]}
    with pytest.raises(ValueError, match='stale'):
        module.validate_container_mounts([row], tmp_path / 'new')
    row['Mounts'][0]['Source'] = str(tmp_path/'new')
    module.validate_container_mounts([row], tmp_path / 'new')


def test_fresh_workcell_seeds_from_artifacts_without_overwriting_live_state(tmp_path):
    module = installer()
    source, old, target = tmp_path/'artifacts', tmp_path/'empty', tmp_path/'state'
    source.mkdir(); target.mkdir()
    for name in ['layout.json','layout.initial.json','connections.json']:(source/name).write_text('{}')
    (target/'layout.json').write_text('{"revision":99}')
    module.seed_workcell_state(old, target, source)
    assert (target/'connections.json').read_text() == '{}'
    assert json.loads((target/'layout.json').read_text())['revision'] == 99


def test_provider_observes_active_profile_changes_without_another_owner(monkeypatch, tmp_path):
    from device_bridges.lerobot.providers.rebot.provider import RebotProvider
    profile=tmp_path/'profile.json';monkeypatch.setenv('AX4LAB_REBOT_PROFILE',str(profile))
    profile.write_text(json.dumps({'paths':{'REBOT_RUNTIME_ROOT':str(tmp_path/'old')}}))
    provider=RebotProvider()
    profile.write_text(json.dumps({'paths':{'REBOT_RUNTIME_ROOT':str(tmp_path/'new')}}))
    assert provider.paths.runtime_root == tmp_path/'new'


def test_rebind_preserves_command_and_does_not_accept_running_container(tmp_path):
    source=Path(__file__).parents[2]/'device_bridges/lerobot/providers/rebot/setup/rebind_containers.py'
    spec=importlib.util.spec_from_file_location('rebot_rebind', source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    row={'Name':'/rebot-planning','State':{'Running':False},'Config':{'Image':'old','Cmd':['bash','-c','original launch'], 'Env':['ROS_DOMAIN_ID=73']},'HostConfig':{'Binds':['/old:/workspace','/state:/runtime-state','/tmp/.X11-unix:/tmp/.X11-unix:ro'],'NetworkMode':'host'}}
    result=module.payload(row,tmp_path/'runtime',tmp_path/'state','rebuilt')
    assert result['Cmd']==row['Config']['Cmd'] and result['Env']==row['Config']['Env']
    assert result['HostConfig']['Binds'][-1]==row['HostConfig']['Binds'][-1]
    assert result['HostConfig']['Binds'][0]==str(tmp_path/'runtime')+':/workspace'
    assert row['Config']['Image']=='old'
    row['State']['Running']=True
    with pytest.raises(ValueError,match='stopped'):module.payload(row,tmp_path/'runtime',tmp_path/'state','rebuilt')
