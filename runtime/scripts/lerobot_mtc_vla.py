"""Resident LeRobot policy slot for the MTC VLA leaf. No devices on Load."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import gc
import json
from pathlib import Path
import sys

RUNTIME = Path(__file__).resolve().parents[1]
REBOT = RUNTIME / 'device_bridges/lerobot/providers/rebot/runtime'
sys.path[:0] = [str(RUNTIME), str(REBOT / 'console')]

from scripts.lerobot_vla_device import cuda_device, require_cuda
from scripts.lerobot_gpu_transfer import GpuServer, workers


def default_roots(memory):
    """Offer the existing saved policy, without importing its robot or task."""
    roots = [RUNTIME / "models"]
    saved = memory / "lerobot_rollout_profile.json"
    if saved.is_file():
        profile = json.loads(saved.read_text(encoding="utf-8"))
        for key in ("policy_path", "policy_checkpoint_path"):
            if profile.get(key):
                path = Path(profile[key]).expanduser()
                if path.is_file():
                    path = path.parent
                if (path / "model.safetensors").is_file():
                    roots.append(path)
    return list(dict.fromkeys(roots))


def checkpoint(name, roots):
    path = Path(name).expanduser().resolve()
    if path.is_dir():
        path = (path / 'model.safetensors').resolve()
    if path.name != 'model.safetensors' or not any(path.is_relative_to(root) for root in roots):
        raise ValueError('Choose model.safetensors from a configured checkpoint directory.')
    for filename in ('config.json', 'model.safetensors', 'policy_preprocessor.json', 'policy_postprocessor.json'):
        if not (path.parent / filename).is_file():
            raise ValueError(f'Missing {filename} beside model.safetensors.')
    return path.parent


@contextmanager
def resident_policy(context, policy):
    # LeRobot 0.7 builds processors and hardware inside build_rollout_context.
    # Supply the already-loaded weights only in this single-flight worker process.
    original = context._load_pretrained_policy
    def reuse(config):
        if config is not policy.config:
            raise ValueError('Unexpected policy configuration during playback.')
        return policy
    context._load_pretrained_policy = reuse
    try:
        yield
    finally:
        context._load_pretrained_policy = original


class LeRobotAdapter:
    def __init__(self, roots, memory, robot_config=None, device=None):
        self.roots = [root.expanduser().resolve() for root in roots]
        self.memory = memory
        self.robot_config = robot_config
        self.device = cuda_device(device)
        self.server = self.gpu = None
        self.policy = self.remote = None
        self.fps = None

    def endpoints(self):
        from device_bridges.lerobot.remote_inference import load_endpoints
        return load_endpoints(self.memory)

    def options(self):
        models = sorted({str(p) for root in self.roots for p in root.rglob('model.safetensors')
                         if (p.parent / 'config.json').is_file()})
        return {'models': models[:100], 'targets': {k: v.name for k,v in self.endpoints().items()},
                'managed': list(workers(self.memory)), 'gpu': self.gpu,
                'robot_configured': self.robot_config is not None}

    def load(self, target, model):
        if target != 'local':
            from scripts.lerobot_remote_probe import discover, describe
            entry = self.endpoints().get(target)
            if entry is None:
                raise ValueError('Unknown inference server.')
            settings = workers(self.memory).get(target)
            if settings and model and not entry.deployment:
                server = GpuServer(settings, entry, checkpoint(model, self.roots))
                try:
                    status = server.start()
                    keys = ('deployment', 'semantics', 'fps', 'expected_artifact')
                    entry = type(entry).model_validate({**entry.model_dump(), **{k: status[k] for k in keys}})
                    describe({'client': entry.client_config(), 'fps': entry.fps})
                except BaseException:
                    server.close()
                    raise
                self.server, self.gpu = server, status['gpu']
                self.remote, self.fps = entry, entry.fps
                return
            if not entry.deployment:
                entry = type(entry).model_validate({**entry.model_dump(), **discover(entry.endpoint)})
            if model and model != entry.deployment:
                raise ValueError('The server has a different model loaded.')
            describe({'client': entry.client_config(), 'fps': entry.fps})
            self.remote, self.fps = entry, entry.fps
            return
        require_cuda(self.device)
        from lerobot.configs.policies import PreTrainedConfig
        from lerobot.rollout.context import _load_pretrained_policy
        folder = checkpoint(model, self.roots)
        config = PreTrainedConfig.from_pretrained(folder, trust_remote_code=False)
        config.pretrained_path = folder
        config.device = self.device
        policy = _load_pretrained_policy(config)
        if {p.device.type for p in policy.parameters()} != {'cuda'}:
            raise RuntimeError('VLA model is not fully on CUDA')
        policy.eval()
        self.gpu = sys.modules['torch'].cuda.get_device_name(self.device)
        self.policy = policy

    def unload(self):
        if self.server:
            self.server.close()
        self.server = self.gpu = None
        self.policy = self.remote = self.fps = None
        gc.collect()
        if 'torch' in sys.modules and sys.modules['torch'].cuda.is_initialized():
            sys.modules['torch'].cuda.empty_cache()

    def play(self, instruction, seconds, cancelled, playing):
        if self.robot_config is None:
            raise ValueError('No robot bound to this worker. Supply --robot-config for playback.')
        import draccus
        from lerobot.scripts import lerobot_rollout  # register LeRobot robot and camera configs
        from lerobot.robots.config import RobotConfig
        from lerobot.rollout import RolloutConfig, context, create_strategy
        from lerobot.inference import RemoteInferenceConfig
        from contextlib import nullcontext

        settings = json.loads(self.robot_config.read_text())
        robot = draccus.decode(RobotConfig, settings['robot'])
        options = dict(robot=robot, fps=self.fps or settings['fps'], duration=seconds,
                       task=instruction, return_to_initial_position=False)
        if self.remote:
            if self.remote.profile_id and self.remote.profile_id != settings.get('profile_id'):
                raise ValueError('Pinned deployment is bound to a different robot profile.')
            options['inference'] = RemoteInferenceConfig(**self.remote.client_config())
        else:
            options['device'] = require_cuda(self.device)
            self.policy.reset()
            options['policy'] = self.policy.config
        cfg = RolloutConfig(**options)
        if cancelled.is_set():
            return
        strategy = create_strategy(cfg.strategy)
        with resident_policy(context, self.policy) if self.policy is not None else nullcontext():
            ctx = context.build_rollout_context(cfg, cancelled)
        engine = ctx.policy.inference
        try:
            strategy.setup(ctx)
            if not cancelled.is_set():
                playing(engine)
                strategy.run(ctx)
            if engine.failed:
                raise RuntimeError('LeRobot inference failed: ' + str(engine.failure_traceback)[-320:])
        finally:
            strategy.teardown(ctx)


def main():
    from rebot_tasks.vla import Server
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-root', type=Path, action='append', default=[])
    parser.add_argument('--robot-config', type=Path, help='LeRobot robot JSON with robot and fps keys')
    parser.add_argument('--device')
    parser.add_argument('--memory', type=Path, default=RUNTIME.parent / 'memory')
    parser.add_argument('--socket-dir', type=Path, default=REBOT / '.runtime/task-console')
    args = parser.parse_args()
    adapter = LeRobotAdapter(args.model_root or default_roots(args.memory),
                             args.memory, args.robot_config, args.device)
    args.socket_dir.mkdir(parents=True, exist_ok=True)
    with Server(args.socket_dir, adapter) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    adapter.unload()


if __name__ == '__main__':
    main()
