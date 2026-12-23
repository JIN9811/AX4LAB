#!/usr/bin/env python3
"""Explicit LeRobot release updates. No scheduler, latest-version polling or hardware control."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

SETUP = Path(__file__).resolve().parent
MANIFEST = SETUP / 'manifests/runtime-dependencies.json'
PATCH = SETUP / 'patches/lerobot-active.patch'
DEFAULT_PROFILE = Path.home() / '.config/ax4lab/rebot.json'


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    os.replace(temp, path)


def settings(profile_path):
    profile = json.loads(profile_path.read_text())
    env = profile['lerobot_environment']
    prefix = Path(env['prefix']).expanduser().absolute()
    source = Path(profile['paths']['REBOT_LEROBOT_ROOT']).expanduser().absolute()
    state = Path(env.get('update_root', '~/.local/share/ax4lab/rebot/lerobot-updates')).expanduser()
    return profile, env, prefix, source, state


@contextmanager
def update_lock(state):
    state.mkdir(parents=True, exist_ok=True)
    with (state / 'update.lock').open('w') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def active_processes(prefix):
    """Do not switch an interpreter that a recording or policy process is using."""
    target = prefix.resolve()
    found = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            executable = (proc / 'exe').resolve(strict=True)
            if executable.is_relative_to(target):
                found.append(int(proc.name))
        except (OSError, RuntimeError):
            pass
    return found


def require_idle(prefix):
    pids = active_processes(prefix)
    if pids:
        raise RuntimeError(f'LeRobot processes are using the environment: {pids}. Stop their session first; no process was stopped.')


def run(argv, log, *, cwd=None, capture=False):
    with log.open('ab') as handle:
        handle.write(('\n$ ' + ' '.join(map(str, argv)) + '\n').encode())
        result = subprocess.run(list(map(str, argv)), cwd=cwd,
            env=os.environ | {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1'},
            stdout=subprocess.PIPE if capture else handle, stderr=handle, check=True)
    return result.stdout.decode().strip() if capture else None


def prepare(profile_path, version):
    if not re.fullmatch(r'v?\d+\.\d+\.\d+(?:[a-zA-Z0-9.-]*)?', version):
        raise ValueError('Specify a release tag, for example v0.7.1')
    version = version if version.startswith('v') else 'v' + version
    profile, env, prefix, source, state = settings(profile_path)
    require_idle(prefix)
    manifest = json.loads(MANIFEST.read_text())
    pin = manifest['lerobot']
    if hashlib.sha256(PATCH.read_bytes()).hexdigest() != pin['patch_sha256']:
        raise ValueError('The local patch does not match the dependency manifest')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    candidate = state / f'{version}-{stamp}'
    candidate.mkdir(parents=True)
    log = candidate / 'update.log'
    checkout = candidate / 'source'
    candidate_prefix = candidate / 'environment'
    receipt = candidate / 'candidate.json'
    record = {'schema': 'ax4lab.lerobot.update.v1', 'version': version, 'ready': False,
        'profile': str(profile_path), 'prefix': str(candidate_prefix), 'source': str(checkout),
        'active_prefix': str(prefix), 'active_source': str(source), 'log': str(log)}
    atomic_json(receipt, record)
    print(f'Preparing {version}; log: {log}', flush=True)
    run(['git', 'clone', '--depth', '1', '--branch', version, pin['upstream'], checkout], log)
    upstream_commit = run(['git', 'rev-parse', 'HEAD'], log, cwd=checkout, capture=True)
    # Fetch the approved patch base so three-way application survives upstream refactors.
    run(['git', 'fetch', '--depth', '1', 'origin', pin['commit']], log, cwd=checkout)
    run(['git', 'apply', '--3way', PATCH], log, cwd=checkout)
    if run(['git', 'ls-files', '-u'], log, cwd=checkout, capture=True):
        raise RuntimeError(f'Patch conflict in {checkout}; the active environment was not changed')
    run(['git', 'add', '-A'], log, cwd=checkout)
    run(['git', '-c', 'user.name=AX4LAB Local Updater', '-c', 'user.email=local-updater@ax4lab.invalid',
         'commit', '--allow-empty', '-m', f'Apply AX4LAB device adapters to {version}'], log, cwd=checkout)
    print('Cloning the working environment and preserving CUDA/DDS packages.', flush=True)
    run([env['conda_executable'], 'create', '-y', '--prefix', candidate_prefix, '--clone', prefix, '--offline'], log)
    python = candidate_prefix / 'bin/python'
    dependencies = manifest['environment']
    extras = ','.join(dependencies['extras'])
    run([python, '-m', 'pip', 'install', '-c', SETUP / dependencies['constraints'],
         '-e', f'{checkout}[{extras}]', *dependencies['additional_packages']], log)
    print('Checking imports, CUDA and existing device adapters without opening hardware.', flush=True)
    run([python, SETUP / 'lerobot_smoke.py'], log)
    run([python, '-m', 'pytest', '-q', *dependencies['essential_tests']], log, cwd=checkout)
    # The AX4LAB wrappers are part of the contract, not just the upstream CLI.
    runtime = SETUP.parents[4]
    for script, args in [
        ('lerobot_isaac_mirror_runtime_wrapper.py', ['teleoperate']),
        ('lerobot_isaac_mirror_runtime_wrapper.py', ['record']),
        ('lerobot_live_rollout_wrapper.py', []), ('lerobot_pi05_rollout_wrapper.py', []),
    ]:
        run([python, runtime / 'scripts' / script, *args, '--help'], log)
    result_patch = run(['git', 'diff', '--binary', upstream_commit, 'HEAD'], log, cwd=checkout, capture=True)
    (candidate / 'applied.patch').write_text(result_patch + '\n')
    record.update(ready=True, upstream_commit=upstream_commit,
        patched_commit=run(['git', 'rev-parse', 'HEAD'], log, cwd=checkout, capture=True))
    atomic_json(receipt, record)
    print(f'Ready: {receipt}', flush=True)
    return receipt


def switch_link(path, target, suffix):
    """Keep every previous tree; only switch stable entry-point symlinks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = None
    moved = False
    temp = path.with_name(path.name + '.next-' + uuid.uuid4().hex)
    temp.symlink_to(target, target_is_directory=True)
    try:
        if path.is_symlink():
            previous = path.resolve()
        elif path.exists():
            previous = path.with_name(path.name + suffix)
            if previous.exists() or previous.is_symlink():
                raise FileExistsError(previous)
            os.rename(path, previous)
            moved = True
        os.replace(temp, path)
    except BaseException:
        if moved:
            os.rename(previous, path)
        raise
    finally:
        temp.unlink(missing_ok=True)
    return previous


def apply(profile_path, receipt):
    profile, env, prefix, source, state = settings(profile_path)
    record = json.loads(receipt.read_text())
    if not record.get('ready') or record.get('applied'):
        raise ValueError('Candidate must be ready and not already applied')
    if record['active_prefix'] != str(prefix) or record['active_source'] != str(source):
        raise ValueError('Candidate belongs to a different installation')
    checkout = Path(record['source'])
    log = Path(record['log'])
    if run(['git', 'status', '--porcelain'], log, cwd=checkout, capture=True):
        raise ValueError('Candidate source changed after verification; prepare it again')
    if run(['git', 'rev-parse', 'HEAD'], log, cwd=checkout, capture=True) != record['patched_commit']:
        raise ValueError('Candidate revision changed after verification')
    require_idle(prefix)
    backup_manifest = receipt.parent / 'previous-manifest.json'
    backup_patch = receipt.parent / 'previous.patch'
    backup_manifest.write_bytes(MANIFEST.read_bytes())
    backup_patch.write_bytes(PATCH.read_bytes())
    previous = {}
    try:
        previous['source'] = switch_link(source, checkout, '-before-' + receipt.parent.name)
        previous['prefix'] = switch_link(prefix, Path(record['prefix']), '-before-' + receipt.parent.name)
        record.update(applied=True, previous={key: str(value) for key, value in previous.items()})
        PATCH.write_bytes((receipt.parent / 'applied.patch').read_bytes())
        manifest = json.loads(MANIFEST.read_text())
        manifest['lerobot'].update(version=record['version'].removeprefix('v'), commit=record['upstream_commit'],
            patch_sha256=hashlib.sha256(PATCH.read_bytes()).hexdigest())
        atomic_json(MANIFEST, manifest)
        atomic_json(receipt, record)
        atomic_json(state / 'active.json', {'receipt': str(receipt), 'version': record['version']})
    except BaseException:
        for key, path in [('prefix', prefix), ('source', source)]:
            if previous.get(key):
                switch_link(path, previous[key], '-failed')
        MANIFEST.write_bytes(backup_manifest.read_bytes())
        PATCH.write_bytes(backup_patch.read_bytes())
        raise
    print(json.dumps({'applied': record['version'], 'python': str(prefix / 'bin/python'),
        'rollback': str(receipt), 'started_services': []}, indent=2))


def rollback(profile_path, receipt):
    _, _, prefix, source, state = settings(profile_path)
    record = json.loads(receipt.read_text())
    if not record.get('applied') or record.get('rolled_back'):
        raise ValueError('Candidate has no active rollback')
    if prefix.resolve() != Path(record['prefix']).resolve():
        raise ValueError('Rollback the latest active update first')
    require_idle(prefix)
    for key, path in [('source', source), ('prefix', prefix)]:
        switch_link(path, Path(record['previous'][key]), '-rollback')
    MANIFEST.write_bytes((receipt.parent / 'previous-manifest.json').read_bytes())
    PATCH.write_bytes((receipt.parent / 'previous.patch').read_bytes())
    record['rolled_back'] = True
    atomic_json(receipt, record)
    atomic_json(state / 'active.json', {'rolled_back': str(receipt)})
    print('Restored the previous source and environment. No service was restarted.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, default=DEFAULT_PROFILE)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('status')
    for action in ['prepare', 'update']:
        sub.add_parser(action).add_argument('--version', required=True)
    for action in ['apply', 'rollback']:
        sub.add_parser(action).add_argument('--candidate', type=Path, required=True)
    args = parser.parse_args()
    args.profile = args.profile.expanduser().absolute()
    _, env, prefix, source, state = settings(args.profile)
    if args.action == 'status':
        print(json.dumps({'python': str(prefix / 'bin/python'), 'environment': str(prefix.resolve()),
            'source': str(source.resolve()), 'conda': env['conda_executable'],
            'pinned_release': json.loads(MANIFEST.read_text())['lerobot'],
            'active_processes': active_processes(prefix), 'automatic_updates': False}, indent=2))
        return
    with update_lock(state):
        if args.action in {'prepare', 'update'}:
            receipt = prepare(args.profile, args.version)
            if args.action == 'update':
                apply(args.profile, receipt)
        elif args.action == 'apply':
            apply(args.profile, args.candidate.resolve())
        else:
            rollback(args.profile, args.candidate.resolve())


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'LeRobot update stopped: {exc}', file=sys.stderr)
        sys.exit(1)
