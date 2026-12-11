"""Read the existing gripper selection; no device or configuration writes."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VR = ROOT.parent / 'rebot-vr-moveit'


def state():
    config = VR / 'config/gripper-assets.json'
    if not config.exists():
        config = ROOT / 'assets/grippers/selection.json'
    data = json.loads(config.read_text())
    if set(data.get('arms', {})) != {'left', 'right'} or any(
        kind not in ('hard', 'soft') for kind in data['arms'].values()
    ):
        raise ValueError('Invalid existing gripper selection')
    data['catalog'] = json.loads((ROOT / 'assets/grippers/catalog.json').read_text())
    return data
