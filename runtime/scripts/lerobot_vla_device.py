"""The model forward pass on AX4LAB machines must use CUDA, never CPU fallback."""
import os
import re


def cuda_device(device=None):
    value = str(device or 'cuda').lower().strip()
    if not re.fullmatch(r'cuda(?::[0-9]+)?', value):
        raise ValueError('VLA inference requires an NVIDIA GPU. Select cuda or cuda:N.')
    return value


def require_cuda(device=None):
    device = cuda_device(device)
    import torch
    if not torch.cuda.is_available() or (':' in device and int(device.split(':')[1]) >= torch.cuda.device_count()):
        raise RuntimeError(f'VLA GPU {device} is not available. CPU fallback is disabled.')
    return device


def check_rollout_gpu():
    device = os.environ.get('AX4LAB_VLA_DEVICE')
    if device:
        require_cuda(device)
