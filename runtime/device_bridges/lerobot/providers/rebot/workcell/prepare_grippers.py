"""Copy the exact removable-finger assets used by RViz, once per kind/jaw."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VR = RUNTIME_ROOT
sys.path.insert(0, str(VR / 'src/rebot_vr_mock'))
from rebot_vr_mock.gripper_assets import ARMS, KINDS, AssetConfig, parts


def prepare():
    dest = ROOT / 'assets/grippers'
    dest.mkdir(exist_ok=True)
    catalog = {}
    for kind in KINDS:
        catalog[kind] = {}
        for jaw in ARMS:
            catalog[kind][jaw] = []
            for i, part in enumerate(parts(kind, jaw)):
                name = f'{kind}_{jaw}_{i}.stl'
                shutil.copy2(VR / 'src/rebot_vr_mock/vendor' / part['mesh'], dest / name)
                catalog[kind][jaw].append({**part, 'url': 'assets/grippers/' + name})
    (dest / 'catalog.json').write_text(json.dumps(catalog, indent=2))
    (dest / 'selection.json').write_text(json.dumps(AssetConfig().read(), indent=2))


if __name__ == '__main__':
    prepare()
