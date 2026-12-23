"""Offline import/ABI check. Does not connect cameras, CAN, ROS or model weights."""
import importlib
import importlib.metadata as metadata
import json
import torch


def check_native_entrypoints():
    """Exercise the upstream calls up to the leader factory without constructing hardware."""
    import inspect
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch

    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
    from scripts import rebot_native_runner

    class LeaderReached(Exception):
        pass

    def substitute_leader(config, **kwargs):
        if kwargs.get('arm_action_prefix', 'probe') != 'probe':
            raise RuntimeError('Lost robot action prefix')
        raise LeaderReached

    for name in ('teleoperate', 'record'):
        module = importlib.import_module('lerobot.scripts.lerobot_' + name)
        entry = inspect.unwrap(getattr(module, name))
        cfg = SimpleNamespace(display_data=False, display_compressed_images=False, fps=30,
                              robot=object(), teleop=object(), dataset=SimpleNamespace(fps=30))
        with patch.multiple(module, init_logging=lambda: None, asdict=lambda _: {},
                            check_control_rate=lambda *a: None, main=lambda: entry(cfg),
                            make_robot_from_config=lambda _: SimpleNamespace(is_connected=False, arm_action_prefix='probe'),
                            make_teleoperator_from_config=substitute_leader):
            try:
                rebot_native_runner.run(module)
            except LeaderReached:
                continue
            raise RuntimeError(f'{name} did not invoke the leader factory')


def main():
    for name in [
        'lerobot.robots.rebot_b601_follower.rebot_b601_follower',
        'lerobot.robots.bi_rebot_b601_follower.bi_rebot_b601_follower',
        'lerobot.teleoperators.rebot_102_leader.rebot_102_leader',
        'lerobot.robots.omx_follower.omx_follower',
        'lerobot.datasets.ax4lab_adapter',
        'lerobot.utils.ax4lab_wandb', 'lerobot.motors.dynamixel.dynamixel',
        'lerobot.scripts.lerobot_record', 'lerobot.scripts.lerobot_train',
        'lerobot.scripts.lerobot_rollout', 'lerobot.policies.pi05.modeling_pi05',
        'lerobot.policies.smolvla.modeling_smolvla', 'lerobot.policies.xvla.modeling_xvla',
        'lerobot_teleoperator_quest3', 'lerobot_teleoperator_rebot_arm_102', 'pyrealsense2', 'torchcodec',
    ]:
        importlib.import_module(name)
    check_native_entrypoints()
    if not torch.cuda.is_available():
        raise RuntimeError('The configured CUDA runtime is unavailable')
    x = torch.ones((8, 8), device='cuda')
    assert (x @ x).sum().item() == 512
    print(json.dumps({name: metadata.version(name) for name in
        ['lerobot', 'torch', 'torchvision', 'numpy', 'motorbridge', 'pyrealsense2']}, indent=2))


if __name__ == '__main__':
    main()
