"""D555 display tolerates bounded depth bias without changing planning heights."""
from pathlib import Path
import sys
import numpy as np
import pytest
from grasp_search_surfaces import BedHeights
from rebot_vr_mock.bed_visual import BedVisualSamples

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ax4lab-workcell'))


def test_bottom_bed_remains_visible_with_depth_bias():
    from height_measurement import bed_surface
    with np.load(Path(__file__).parent / 'fixtures/d555-bed-bottom.npz') as data:
        plane = bed_surface(data['local'], data['uv'], np.ones(len(data['local']), bool),
                            [0, 0, 0], data['shape'], height_range_m=(.0622, .3622))
    down = 342.2 - plane['height_above_support_mm']
    assert 260 < down < 280
    assert plane['plane']['points'] > 1000
    display = BedVisualSamples(['printer_right'])
    confirmed = BedHeights()
    for _ in range(3):
        result = display.update({'printer_right': down})
        confirmed.observe({'printer_right': down})
    assert result == {'printer_right': 260.}
    assert 'printer_right' not in confirmed.down
    for _ in range(3):
        result = display.update({'printer_right': 235.})
    assert result == {'printer_right': 235.}
    assert display.update({'printer_right': 290.}) == {}


def test_default_bed_measurement_remains_strict():
    from bed_calibration import bed_down_from_height
    with pytest.raises(ValueError, match='outside model travel'):
        bed_down_from_height(70., 342.2)
