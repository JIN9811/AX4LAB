import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from replay36 import Replay, warp_surface


class ReplayTest(unittest.TestCase):
    def test_translation(self):
        rng = np.random.default_rng(3612)
        q = rng.uniform(size=(65, 3))
        v = rng.uniform(size=(15, 3))
        transfer = warp_surface(v, q)
        np.testing.assert_allclose(
            transfer(q + np.array([1, 2, 3])), v + [1, 2, 3], atol=1.0e-6
        )

    def test_read_only(self):
        r = Replay()
        with self.assertRaises(RuntimeError):
            r.step(0.005)
        with self.assertRaises(ValueError):
            r.reset("nonexistent")
