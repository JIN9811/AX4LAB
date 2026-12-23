import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rom import evaluate, force, identify, prior, rollout


class ReducedTests(unittest.TestCase):
    def test_forward(self):
        theta = prior(0.21)
        d = np.linspace(0, 36, 361)
        y = force(d, theta)
        self.assertEqual(y[0], 0)
        self.assertTrue((y >= 0).all())
        self.assertFalse(np.allclose(y, force(d, prior(0.18))))
        with self.assertRaises(ValueError):
            force(np.array([39, 40]), theta)

    def test_inverse(self):
        d = np.linspace(0, 36, 361)
        theta = prior(0.21)
        y = force(d, theta * np.array([0.9, 0.8, 1, 1, 1, 1, 1]))
        b, _meta = identify([(d, y)], theta)
        self.assertLess(np.sqrt(np.mean((force(d, b) - y) ** 2)), 40)
        with self.assertRaises(ValueError):
            identify([(d[:-1], y[:-1])], theta)

    def test_geometry(self):
        v = np.array([[0.0, 0.0, 0.0], [0.025, 0.025, 0.025], [0.025, 0.025, 0.05]])
        d = np.linspace(0, 36, 185)
        pos = rollout(v, d, prior(0.21))
        np.testing.assert_allclose(pos[0], v, atol=1.0e-8)
        np.testing.assert_allclose(pos[:, 2, 2], (0.05 - d * 0.001), atol=1.0e-7)
        self.assertTrue((np.diff(pos[:, :, 2], axis=1) > 0).all())

    def test_overlap(self):
        x = np.linspace(0, 36, 361)
        m = evaluate(x, x, x[1:], x[1:])
        self.assertEqual(m["rmse_N"], 0.0)
        self.assertEqual(m["interval_mm"][0], 0.1)
        with self.assertRaises(ValueError):
            evaluate(x[:-1], x[:-1], x, x)
