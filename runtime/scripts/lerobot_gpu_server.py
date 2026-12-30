"""LeRobot GPU server run over an authenticated SSH channel, not a public upload API."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading


def report(**fields):
    print("AX4LAB " + json.dumps(fields), flush=True)


def receive(stream, root, manifest):
    """Keep incomplete transfers out of the selectable, content-addressed cache."""
    key = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    folder = root / key
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_dir():
        for name, (_, expected) in manifest.items():
            with (folder / name).open('rb') as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
                    raise ValueError('Cached checkpoint checksum mismatch: ' + name)
        report(transfer='cached')
        return folder
    with tempfile.TemporaryDirectory(dir=root) as work:
        report(transfer='send')
        for name, (size, expected) in manifest.items():
            if Path(name).name != name or not name.endswith(('.json', '.safetensors')):
                raise ValueError('Unexpected checkpoint file')
            remaining = size
            digest = hashlib.sha256()
            with (Path(work) / name).open('xb') as f:
                while remaining:
                    block = stream.read(min(1024 * 1024, remaining))
                    if not block:
                        raise EOFError('Interrupted checkpoint transfer')
                    digest.update(block)
                    f.write(block)
                    remaining -= len(block)
            if digest.hexdigest() != expected:
                raise ValueError('Checkpoint checksum mismatch: ' + name)
        os.rename(work, folder)
    return folder


def serve():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA unavailable on inference host; no CPU fallback')
    from lerobot.inference import FeatureSpec
    from lerobot.remote_inference import PolicyServer, SessionWorker, load_deployment
    from lerobot.remote_inference.configs import ServerConfig, ExecutionConfig, ModelConfig
    from lerobot.transport import ZenohConfig, ZenohTransport

    stream = sys.stdin.buffer
    spec = json.loads(stream.readline())
    root = Path(sys.argv[1]) / 'ax4lab-checkpoints'
    folder = receive(stream, root, spec['files'])
    port = int(spec['port'])
    cfg = ServerConfig(
        deployment='vla-' + folder.name[:24],
        model=ModelConfig(repo_or_path=str(folder), device='cuda', trust_remote_code=False),
        execution=ExecutionConfig(action_fps=spec['fps']),
        zenoh=ZenohConfig(mode='peer', listen_endpoints=[f'tcp/127.0.0.1:{port}']),
        semantics=spec['semantics'], robot_type=spec['robot_type'],
        features=[FeatureSpec(**f) for f in spec['features']],
        action_feature=FeatureSpec(**spec['action_feature']),
    )
    runner, identity = load_deployment(cfg)
    if {p.device.type for p in runner.policy.parameters()} != {'cuda'}:
        raise RuntimeError('Policy is not fully on CUDA')
    worker = SessionWorker(
        runner, deployment=cfg.deployment, artifact_identity=identity, semantics=cfg.semantics,
        action_deadline_s=cfg.execution.action_deadline_s, language_deadline_s=cfg.language.deadline_s,
        idle_timeout_s=cfg.execution.idle_timeout_s, max_input_chars=cfg.language.max_input_chars,
        max_output_chars=cfg.language.max_output_chars,
    )
    server = PolicyServer(worker, ZenohTransport(cfg.zenoh))

    def monitor():
        stream.read(1)
        server.stop(reason='SSH control channel closed')

    threading.Thread(target=monitor, daemon=True).start()
    report(deployment=cfg.deployment, expected_artifact=identity, gpu=torch.cuda.get_device_name(),
           device='cuda', allocated_bytes=torch.cuda.memory_allocated(), fps=spec['fps'],
           semantics=cfg.semantics)
    server.serve()


if __name__ == '__main__':
    try:
        serve()
    except Exception as exc:
        report(error=str(exc)[:400] or type(exc).__name__)
        sys.exit(1)
