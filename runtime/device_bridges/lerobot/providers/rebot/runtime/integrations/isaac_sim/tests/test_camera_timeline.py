import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cameras import Cameras


def camera():
    camera = Cameras.__new__(Cameras)
    camera.runtime = SimpleNamespace(timeline=SimpleNamespace(is_playing=lambda: True, get_current_time=lambda: 2.))
    camera.last = 0.
    camera.last_sim_time = 286.
    reference = Mock(get_data=lambda: {'referenceTimeNumerator': 1900, 'referenceTimeDenominator': 1000})
    camera.items = {'right': {'frame_time': 285., 'latest': ('old', 'old', {}),
                              'reference': reference,
                              'parameters': Mock(get_data=lambda: {'valid': True}),
                              'color_annotator': Mock(get_data=lambda: np.ones((2,2,4))),
                              'depth_annotator': Mock(get_data=lambda: np.ones((2,2)))}}
    camera.publish = Mock()
    return camera


def test_rewind_accepts_new_epoch_instead_of_waiting_for_old_timestamp():
    c = camera();c.update(None)
    c.publish.assert_called_once()
    assert c.items['right']['frame_time'] == 1.9
    assert 'latest' not in c.items['right']  # fake publisher doesn't create a fresh sample


def test_stop_invalidates_capture_and_rejects_previous_epoch_render(tmp_path):
    c = camera();c.physics_stopped(None)
    with pytest.raises(RuntimeError, match='no synchronized'):
        c.capture(tmp_path)
    c.items['right']['reference'].get_data=lambda: {'referenceTimeNumerator': 285, 'referenceTimeDenominator': 1}
    c.update(None)
    c.publish.assert_not_called()
    assert 'latest' not in c.items['right']


def test_publication_owns_host_copies_after_annotators_reuse_buffers():
    c = camera();c.update(None)
    rgb, depth = c.publish.call_args.args[2:4]
    assert rgb.shape == (2,2,3) and depth.shape == (2,2)
    assert rgb.flags.owndata and depth.flags.owndata
