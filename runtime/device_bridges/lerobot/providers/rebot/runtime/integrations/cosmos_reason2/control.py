#!/usr/bin/env python3
"""Start/stop/download/assess Cosmos Reason 2 without robot or simulator control."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from integrations.cosmos_reason2.config import CAMERAS, ENV, MODEL, PORT, REVISION, STATE


def api(path, body=None, target='isaac'):
    base = f'http://127.0.0.1:{PORT}'
    headers = {'X-AX4LAB-Target': target, 'Content-Type': 'application/json'}
    if body is not None:
        with urllib.request.urlopen(base + '/api/session', timeout=3) as response:
            headers['X-Rebot-Token'] = json.load(response)['token']
    req = urllib.request.Request(base + path, headers=headers,
        data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(json.loads(exc.read()).get('error', str(exc))) from exc


def owned_pid():
    try:
        pid = int((STATE / 'pid').read_text())
        command = Path(f'/proc/{pid}/cmdline').read_bytes()
        return pid if b'integrations.cosmos_reason2.server' in command else None
    except (OSError, ValueError):
        return None


def start():
    if owned_pid():
        return api('/api/reason/status')
    STATE.mkdir(parents=True, exist_ok=True)
    python = ENV / 'bin/python'
    if not python.is_file():
        raise RuntimeError('Install the Reason 2 environment first; see integrations/cosmos_reason2/README.md')
    with (STATE / 'service.log').open('a') as log:
        process = subprocess.Popen([str(python), '-m', 'integrations.cosmos_reason2.server'],
            cwd=ROOT, env=os.environ | {'PYTHONPATH': str(ROOT), 'OMP_NUM_THREADS': '4',
                'TOKENIZERS_PARALLELISM': 'false'}, stdout=log, stderr=log, start_new_session=True)
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError('Reason 2 exited; inspect ' + str(STATE / 'service.log'))
        try:
            status = api('/api/reason/status')
            if status.get('pid') != process.pid:
                raise RuntimeError('Reason port is occupied by another process.')
            (STATE / 'pid').write_text(str(process.pid))
            return status
        except OSError:
            time.sleep(.1)
    raise RuntimeError('Reason 2 startup timed out; inspect service.log')


def stop():
    pid = owned_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(600):
            with socket.socket() as probe:
                probe.settimeout(.1)
                listening = probe.connect_ex(('127.0.0.1', PORT)) == 0
            if not owned_pid() and not listening:
                break
            time.sleep(.05)
        else:
            raise RuntimeError('Reason 2 process has not stopped.')
    # SIGKILL of the facade does not stop a Docker GPU worker. Reap only our
    # labelled worker before a restart/explicit Transformers rollback.
    from integrations.cosmos_reason2.vllm_backend import VllmEngine
    VllmEngine().unload()
    (STATE / 'pid').unlink(missing_ok=True)
    return {'stopped': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('stop', 'status', 'unload', 'warm', 'download'):
        sub.add_parser(name)
    for name in ('start', 'restart'):
        command = sub.add_parser(name)
        command.add_argument('--backend', choices=['vllm', 'transformers'])
        command.add_argument('--idle-unload-s', type=int, help='0 keeps the loaded model resident')
    assess = sub.add_parser('assess')
    assess.add_argument('--target', required=True, choices=['physical', 'isaac'])
    assess.add_argument('--camera', default='right_wrist', choices=CAMERAS)
    assess.add_argument('--capture', type=Path, help='Existing RGB/metadata capture directory')
    assess.add_argument('--question', default='')
    assess.add_argument('--model', default='reason2', choices=['reason1', 'reason2'])
    assess.add_argument('--wait', action='store_true')
    assess.add_argument('--reasoning', action='store_true', help='Request the optional, slower reasoning trace')
    result = sub.add_parser('result')
    result.add_argument('id')
    result.add_argument('--target', required=True, choices=['physical', 'isaac'])
    args = parser.parse_args()
    if args.command in ('start', 'stop', 'restart'):
        STATE.mkdir(parents=True, exist_ok=True)
        with (STATE / 'control.lock').open('a') as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('Another Reason lifecycle command is in progress.')
            return execute(args)
    return execute(args)


def execute(args):
    if args.command == 'download':
        python = ENV / 'bin/python'
        code = ('from huggingface_hub import snapshot_download; '
                f'print(snapshot_download({MODEL!r}, revision={REVISION!r}, '
                "allow_patterns=['*.json','*.safetensors','*.txt','*.jinja','*.model'], max_workers=2))")
        return subprocess.call([str(python), '-c', code], env=os.environ | {'HF_HUB_DISABLE_XET': '1'})
    if args.command in ('stop', 'restart'):
        value = stop()
    if args.command in ('start', 'restart'):
        if args.backend or args.idle_unload_s is not None:
            from integrations.cosmos_reason2.config import settings
            config = settings()
            if args.backend:
                config = {'backend': args.backend, 'idle_unload_s': 0 if args.backend == 'vllm' else 300}
            if args.idle_unload_s is not None:
                if args.idle_unload_s < 0:
                    raise ValueError('--idle-unload-s must be nonnegative')
                config['idle_unload_s'] = args.idle_unload_s
            if owned_pid():
                raise RuntimeError('Use restart to change settings on a running Reason service.')
            STATE.mkdir(parents=True, exist_ok=True)
            temporary = STATE / 'settings.tmp'
            temporary.write_text(json.dumps(config, indent=2))
            temporary.replace(STATE / 'settings.json')
        value = start()
    elif args.command == 'status':
        value = api('/api/reason/status')
    elif args.command == 'unload':
        value = api('/api/reason/unload', {})
    elif args.command == 'warm':
        value = api('/api/reason/warm', {})
    elif args.command == 'result':
        value = api('/api/reason/jobs/' + args.id, target=args.target)
    elif args.command == 'assess':
        if args.target == 'physical' and args.capture is None:
            raise ValueError('Physical target requires --capture from the existing robot camera pipeline.')
        source = {'kind': 'capture' if args.capture else 'isaac_camera', 'camera': args.camera}
        if args.capture:
            source['directory'] = str(args.capture.expanduser().resolve())
        value = api('/api/reason/assess', {'source': source, 'question': args.question,
                                        'model': args.model, 'reasoning': args.reasoning}, args.target)
        if args.wait:
            print(json.dumps(value, ensure_ascii=False), flush=True)
            while value['status'] == 'RUNNING':
                time.sleep(1)
                value = api('/api/reason/jobs/' + value['id'], target=args.target)
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return 1 if value.get('status') == 'FAILED' else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print('ax4lab-reason2: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
