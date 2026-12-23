"""A live bed estimate must not move the authored exterior observation goal."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('filename,side,height', [
    ('printer-scale-utm-left.json', 'left', .3569570857991027),
    ('printer-scale-utm-right.json', 'right', .36921974378160243),
    ('printer-pick.json', 'right', .36921974378160243),
])
def test_observation_uses_the_fixed_printer_body(filename, side, height):
    task = json.loads((ROOT / 'console/examples' / filename).read_text())
    first = task['root']['children'][0]
    if filename.startswith('printer-scale-utm-'):
        assert first['params']['velocity'] == first['params']['acceleration'] == 1.
    nodes = first['params']['mtc_task']['nodes']
    camera = nodes[2]['children']['nodes'][0]['params']
    # Resolve the authored frame against two scenes differing only in bed Z.
    # This reproduces the 207 mm jump without planning or commanding a robot.
    goals = []
    for down in (232.2069110339911, 24.89502931064129):
        frames = {f'ax4lab_printer_{side}_fixed': .2,
                  f'ax4lab_printer_{side}_bed_z': .2 + (260. - down) / 1000.}
        goals.append(frames[camera['frame']] + camera['xyz_m'][2])
    assert goals == pytest.approx([.2 + height, .2 + height])
    assert camera['quaternion_xyzw'] == pytest.approx(
        [.8696749694366505, 0., 0., -.4936248044166349])
