"""Resolve the shared LeRobot interpreter independently of motor/ROS environments."""
import json
import os
from pathlib import Path


def lerobot_python():
    profile_path = Path(os.environ.get('AX4LAB_REBOT_PROFILE', '~/.config/ax4lab/rebot.json')).expanduser()
    profile = json.loads(profile_path.read_text()) if profile_path.exists() else {}
    configured = os.environ.get('REBOT_LEROBOT_PYTHON') or profile.get('paths', {}).get('REBOT_LEROBOT_PYTHON')
    return Path(configured or '~/miniforge3/envs/lerobot/bin/python').expanduser()
