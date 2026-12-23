import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class ExperimentTests(unittest.TestCase):
    def test_scope(self):
        from contracts import check_inputs, protocol

        p = protocol()
        self.assertAlmostEqual(p["time_s"][-1], 1080)
        self.assertAlmostEqual(p["gap_mm"][-1], 14)
        self.assertEqual(len(p["video_mm"]), 185)
        self.assertAlmostEqual(p["video_mm"][92], 18)
        for bad in ["utm", "trial_id", "fitted_E", "future_rgb"]:
            with self.assertRaises(ValueError):
                check_inputs({**p, bad: 1})
        check_inputs(p)

    def test_split_and_units(self):
        from contracts import folds, read_trial, validate_split

        self.assertEqual(set(folds()), {"1", "2", "3"})
        for key, train in folds().items():
            self.assertEqual(len(train), 2)
            self.assertNotIn(key, train)
            with self.assertRaises(ValueError):
                validate_split(train + [key], key)
        with tempfile.TemporaryDirectory() as root:
            f = Path(root) / "raw.csv"
            f.write_text(
                "Time,Load,Disp,Table\nsec,kgf,mm,mm\n0,1,0.01,0\n1080,2,36,0\n"
            )
            d, force = read_trial(f)
            self.assertEqual(d[0], 0.01)
            self.assertAlmostEqual(force[-1], 19.6133)
            f.write_text(f.read_text().replace("kgf", "lb"))
            with self.assertRaises(ValueError):
                read_trial(f)

    def test_physics_quality(self):
        from physics_newton import audit

        d = np.linspace(0, 36, 101)
        z = np.zeros_like(d)
        f = d * 100
        self.assertTrue(audit(d, f, f, z, z)["passed"])
        self.assertFalse(audit(d * 0.9, f, f, z, z)["passed"])
        self.assertFalse(audit(d, f, f * 0.8, z, z)["passed"])
        self.assertFalse(audit(d, z, z, z, z)["passed"])
        self.assertFalse(audit(d, f, f, z + 0.11, z)["passed"])
        self.assertFalse(audit(d, f, f, z, z + np.nan)["passed"])

    def test_mesh_mass(self):
        from physics_newton import particles

        v = np.array(
            [[0.0, 0.0, 0.0], [0.05, 0.0, 0.0], [0.0, 0.05, 0.0], [0.0, 0.0, 0.05]]
        )
        q, volume = particles(v, np.array([[0, 1, 2, 3]]), 1)
        self.assertAlmostEqual(volume.sum(), 0.05**3 / 6, places=11)
        self.assertTrue((volume > 0).all())
        self.assertTrue(np.isfinite(q).all())


if __name__ == "__main__":
    unittest.main()
