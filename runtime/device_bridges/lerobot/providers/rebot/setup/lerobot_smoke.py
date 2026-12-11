"""Offline import/ABI check. Does not connect cameras, CAN, ROS or model weights."""
import importlib
import importlib.metadata as metadata
import json
import torch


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
    if not torch.cuda.is_available():
        raise RuntimeError('The configured CUDA runtime is unavailable')
    x = torch.ones((8, 8), device='cuda')
    assert (x @ x).sum().item() == 512
    print(json.dumps({name: metadata.version(name) for name in
        ['lerobot', 'torch', 'torchvision', 'numpy', 'motorbridge', 'pyrealsense2']}, indent=2))


if __name__ == '__main__':
    main()
