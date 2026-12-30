"""Transfer one LeRobot checkpoint to a trusted compute host. No local policy imports."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shlex
import subprocess
import threading


def workers(memory):
    path = memory / 'lerobot_vla_workers.json'
    return json.loads(path.read_text()) if path.exists() else {}


def deployment(folder, port):
    config = json.loads((folder / 'config.json').read_text())
    metadata = folder / 'meta/info.json'
    if not metadata.exists() and (folder / 'train_config.json').is_file():
        dataset = json.loads((folder / 'train_config.json').read_text()).get('dataset') or {}
        if dataset.get('root'):
            metadata = Path(dataset['root']).expanduser() / 'meta/info.json'
    info = json.loads(metadata.read_text()) if metadata.is_file() else {}
    fps = info.get('fps') or config.get('fps')
    if not fps or int(fps) != fps or not 1 <= fps <= 120:
        raise ValueError('No valid action FPS. Keep the training dataset meta/info.json with the checkpoint.')
    features = info.get('features', {})
    semantics = 'lerobot-' + hashlib.sha256(json.dumps(
        [info.get('robot_type'), features.get('action'), features.get('observation.state')],
        sort_keys=True).encode()).hexdigest()[:20]

    def feature(name, value):
        shape = value['shape']
        if value['type'] == 'VISUAL':
            c, h, w = shape
            return dict(name=name, shape=[h,w,c], dtype='uint8', kind='rgb', semantics=name)
        names = features.get(name, {}).get('names') or value.get('names') or []
        if name == 'action':
            names = config.get('action_feature_names') or names
        if not names:
            raise ValueError(f'Missing component order for {name}: provide dataset meta/info.json.')
        return dict(name=name, shape=shape, dtype='float32', names=names, semantics=semantics)

    manifest = {}
    for path in sorted(folder.iterdir()):
        if (path.name not in ('config.json','model.safetensors','policy_preprocessor.json','policy_postprocessor.json')
                and not re.fullmatch(r'policy_(?:pre|post)processor_step_[\w.-]+\.safetensors', path.name)):
            continue
        if not path.is_file() or path.is_symlink():
            raise ValueError('Invalid model asset: ' + path.name)
        with path.open('rb') as source:
            manifest[path.name] = [path.stat().st_size, hashlib.file_digest(source, 'sha256').hexdigest()]
    return dict(files=manifest, port=port, fps=int(fps), semantics=semantics,
                robot_type=info.get('robot_type') or '',
                features=[feature(k,v) for k,v in config['input_features'].items()],
                action_feature=feature('action',config['output_features']['action']))


class GpuServer:
    """Own just the child started for this slot. Its control pipe also leases the GPU."""
    def __init__(self, settings, entry, folder):
        self.settings, self.folder = settings, folder
        if not entry.endpoint.startswith('tcp/127.0.0.1:'):
            raise ValueError('Managed inference requires a loopback tunnel endpoint.')
        self.port = int(entry.endpoint.rsplit(':', 1)[1])
        self.host = settings['ssh']
        if not re.fullmatch(r'[\w.][\w.@-]*', self.host):
            raise ValueError('Invalid inference SSH destination')
        self.ssh = ['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
                    '-oConnectTimeout=6', '-oServerAliveInterval=10', '-oServerAliveCountMax=3',
                    '-oExitOnForwardFailure=yes']
        if settings.get('known_hosts'):
            self.ssh.append('-oUserKnownHostsFile=' + settings['known_hosts'])
        control = os.environ.get('AX4LAB_VLA_SSH_CONTROL') or settings.get('control_path')
        if control:
            self.ssh += ['-S',control]
        self.forward = f'127.0.0.1:{self.port}:127.0.0.1:{self.port}'
        self.multiplexed = False
        self.proc = None
        self.messages = queue.Queue()

    def _read(self):
        for line in self.proc.stdout:
            if line.startswith(b'AX4LAB '):
                self.messages.put(json.loads(line[7:]))
        self.messages.put({'error':'Inference host disconnected. Check SSH, environment and port.'})

    def _next(self):
        try:
            message = self.messages.get(timeout=180)
        except queue.Empty as exc:
            raise TimeoutError('GPU server did not respond') from exc
        if message.get('error'):
            raise RuntimeError(message['error'])
        return message

    def start(self):
        spec = deployment(self.folder, self.port)
        base = Path(self.settings['directory'])
        if not base.is_absolute():
            raise ValueError('Inference directory must be absolute')
        source = Path(__file__).with_name('lerobot_gpu_server.py').read_text()
        command = shlex.join(['env', 'HF_HOME='+str(base/'hf'), 'HF_HUB_OFFLINE=1',
                              'OMP_NUM_THREADS=1', 'OPENBLAS_NUM_THREADS=1',
                              str(base/'venv/bin/python'), '-u', '-c', source, str(base)])
        try:
            if '-S' in self.ssh and subprocess.run(
                    self.ssh + ['-O','check',self.host], capture_output=True).returncode == 0:
                subprocess.run(self.ssh + ['-O','forward','-L',self.forward,self.host], check=True)
                self.multiplexed = True
            forward = [] if self.multiplexed else ['-L',self.forward]
            self.proc = subprocess.Popen(self.ssh + forward + [self.host,command],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            threading.Thread(target=self._read,daemon=True).start()
            pipe = self.proc.stdin
            pipe.write(json.dumps(spec).encode()+b'\n')
            pipe.flush()
            self.transfer = self._next()['transfer']
            if self.transfer == 'send':
                for name in spec['files']:
                    with (self.folder/name).open('rb') as file:
                        while chunk := file.read(1024*1024):
                            pipe.write(chunk)
                pipe.flush()
            status = self._next()
            if status.get('device') != 'cuda' or not status.get('allocated_bytes'):
                raise RuntimeError('Remote model is not on CUDA')
            return status
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                self.proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
            self.proc = None
        if self.multiplexed:
            subprocess.run(self.ssh + ['-O','cancel','-L',self.forward,self.host], capture_output=True)
            self.multiplexed = False
