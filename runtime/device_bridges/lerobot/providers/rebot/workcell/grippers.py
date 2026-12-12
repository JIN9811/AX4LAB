"""Read the existing gripper selection; no device or configuration writes."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VR = RUNTIME_ROOT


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
