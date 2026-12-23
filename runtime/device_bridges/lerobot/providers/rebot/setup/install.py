#!/usr/bin/env python3
"""Prepare the consolidated source and activate CLI mappings during an idle window.

Never starts a service, changes torque, or overwrites live calibration/task data.
The local profile contains machine paths; do not commit it.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

PROVIDER = Path(__file__).resolve().parents[1]
REPO = PROVIDER.parents[4]
sys.path.insert(0, str(PROVIDER / 'runtime'))
from rebot_paths import resolve_paths


def hydrate(paths):
    entries = json.loads((PROVIDER / 'setup/manifests/assets.json').read_text())['entries']
    missing = []
    for item in entries:
        dest = (REPO / item['destination']).resolve(strict=False)
        # Resolve only the parent: a previous preparation may use an artifact symlink.
        dest = REPO / item['destination']
        if not dest.parent.resolve().is_relative_to(PROVIDER):
            raise ValueError('Asset destination escapes provider')
        if dest.exists() and not dest.is_symlink():
            continue  # Preserve mutable local data and calibration.
        source = paths.artifact_root / item['sha256'][:2] / item['sha256']
        if not source.is_file():
            missing.append(item['destination'])
            continue
        if hashlib.sha256(source.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Artifact hash mismatch: ' + item['destination'])
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            dest.unlink()
        shutil.copy2(source, dest)
    if missing:
        raise ValueError(f'{len(missing)} local artifacts missing; restore the declared artifact store first: ' + ', '.join(missing[:3]))
    return len(entries)


def active_owners():
    owners = []
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            args = (proc / 'cmdline').read_bytes().split(b'\0')
        except OSError:
            continue
        if b'rebot_tasks.target_gateway' in args or any(arg.endswith((b'/hardware_sink.py', b'/hardware_vr.py', b'/grasp_search.py', b'/server.py'))
               and (b'rebot' in arg or b'workcell' in arg) for arg in args):
            owners.append(int(proc.name))
    result = subprocess.run(['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True, check=True)
    containers = set(result.stdout.splitlines()) & {'rebot-planning', 'rebot-vr-physical', 'rebot-task-console'}
    return {'pids': owners, 'containers': sorted(containers)}


def validate_container_mounts(containers, runtime):
    for row in containers:
        mounts = {item['Destination']: Path(item['Source']).resolve() for item in row.get('Mounts', []) if item.get('Type', 'bind') == 'bind'}
        stale_data = row.get('Name') == '/rebot-task-console' and mounts.get('/data') != (runtime / '.runtime/task-console').resolve()
        if stale_data or mounts.get('/workspace', runtime.resolve()) != runtime.resolve():
            raise ValueError('Container has stale workspace mount: ' + row['Name'] + '. Rebind stopped planning containers or archive the stopped task console before activation.')


def seed_runtime_state(old_runtime, runtime):
    source, target = old_runtime / '.runtime', runtime / '.runtime'
    if source == target:
        if target.is_symlink():
            raise ValueError('Runtime state must be a real directory visible at /workspace/.runtime')
        target.mkdir(parents=True, exist_ok=True)
    elif not target.exists() and not target.is_symlink():
        if source.exists(): shutil.copytree(source, target)
        else: target.mkdir(parents=True)
    else:
        raise ValueError('New runtime already has distinct state; reconcile before activation')


def seed_workcell_state(source, target, artifacts):
    target.mkdir(parents=True, exist_ok=True)
    for name in ['layout.json', 'layout.initial.json', 'connections.json', 'history', 'evidence', '.position-jobs']:
        origin = source / name
        if not origin.exists(): origin = artifacts / name
        dest = target / name
        if origin.exists() and not dest.exists():
            if origin.is_dir(): shutil.copytree(origin, dest)
            else: shutil.copy2(origin, dest)


def stopped_containers():
    result = subprocess.run(['docker', 'ps', '-a', '--format', '{{.Names}}'], capture_output=True, text=True, check=True)
    names = sorted(set(result.stdout.splitlines()) & {'rebot-planning', 'rebot-vr-physical', 'rebot-task-console'})
    if not names: return []
    return json.loads(subprocess.check_output(['docker', 'inspect', *names], text=True))


def activate(profile_path, profile, *, staged=False):
    active = active_owners()
    if active['pids'] or active['containers']:
        raise ValueError('Runtime still active; stop it through the existing lifecycle before cutover: ' + json.dumps(active))
    paths = resolve_paths(environ=os.environ | {'AX4LAB_REBOT_PROFILE': str(profile_path)})
    runtime = PROVIDER / 'runtime'
    for required in ['install/setup.bash', 'console/web/dist/index.html']:
        if not (runtime / required).is_file():
            raise ValueError('Build the new runtime before activation: ' + required)
    validate_container_mounts(stopped_containers(), runtime)
    old_runtime = paths.runtime_root
    new_workcell_state = paths.state_root.parent / 'workcell'
    if not staged:
        seed_runtime_state(old_runtime, runtime)
    elif not (runtime / '.runtime').is_dir() or (runtime / '.runtime').is_symlink():
        raise ValueError('Staged runtime state must be a local directory')
    seed_workcell_state(paths.workcell_state_root, new_workcell_state, PROVIDER / 'workcell')
    commands = json.loads((PROVIDER / 'setup/cli_manifest.json').read_text())['commands']
    bindir = Path(profile.get('bin_dir', str(Path.home() / '.local/bin')))
    bindir.mkdir(parents=True, exist_ok=True)
    previous = {}
    for name in commands:
        command = bindir / name
        if command.is_symlink():
            previous[name] = os.readlink(command)
        elif command.exists():
            if not command.read_bytes().startswith(b'#!/bin/sh\n# AX4LAB manipulation CLI\n'):
                raise ValueError('Refusing to replace an unmanaged command: ' + name)
            previous[name] = dict(script=command.read_text())
        else:
            previous[name] = None
    backup = profile_path.with_name(profile_path.stem + '-rollback-' + str(int(time.time())) + '.json')
    backup.write_text(json.dumps({'profile': profile, 'cli': previous}, indent=2) + '\n')
    profile.setdefault('paths', {}).update(REBOT_RUNTIME_ROOT=str(runtime), AX4LAB_WORKCELL=str(PROVIDER / 'workcell'),
        REBOT_WORKCELL_STATE_ROOT=str(new_workcell_state), REBOT_MODEL_SOURCES_ROOT=str(PROVIDER / 'model_sources'))
    temp = profile_path.with_suffix('.tmp')
    temp.write_text(json.dumps(profile, indent=2) + '\n')
    temp.chmod(0o600)
    os.replace(temp, profile_path)
    for name, relative in commands.items():
        target = runtime / relative
        temp = bindir / (name + '.new')
        temp.unlink(missing_ok=True)
        temp.write_text('#!/bin/sh\n# AX4LAB manipulation CLI\nexec /usr/bin/python3 '
                        + shlex.quote(str(target)) + ' "$@"\n')
        temp.chmod(0o755)
        os.replace(temp, bindir / name)
    return {'activated': True, 'rollback': str(backup), 'started_services': []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare-only', action='store_true')
    mode.add_argument('--activate', action='store_true')
    parser.add_argument('--build-ui', action='store_true')
    args = parser.parse_args()
    profile = json.loads(args.profile.read_text())
    paths = resolve_paths(environ=os.environ | {'AX4LAB_REBOT_PROFILE': str(args.profile)})
    if args.activate:
        result = activate(args.profile, profile)
    else:
        result = {'prepared_artifacts': hydrate(paths), 'activated': False}
        if args.build_ui:
            web = PROVIDER / 'runtime/console/web'
            subprocess.run(['npm', 'ci'], cwd=web, check=True)
            subprocess.run(['npm', 'run', 'build'], cwd=web, check=True)
        result['runtime_root'] = str(PROVIDER / 'runtime')
    print(json.dumps(result, indent=2))

if __name__ == '__main__':
    main()
