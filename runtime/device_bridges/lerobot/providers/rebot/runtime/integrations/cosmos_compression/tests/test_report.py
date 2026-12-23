import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report36 import red_extent, validate_record


class TestReport(unittest.TestCase):
    def test_record(self):
        self.assertRaises(
            ValueError, validate_record, "A", {"label": "A", "calibrated_on": ["1"]}
        )
        self.assertRaises(
            ValueError,
            validate_record,
            "B-holdout-2",
            {"label": "B-holdout-2", "calibrated_on": ["1", "2"]},
        )

    def test_geometry(self):
        x = np.zeros((120, 90, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            red_extent(x)
        x[0:20, 10:40, 2] = 225
        self.assertEqual(red_extent(x), (0, 19))

    def test_measurements_provenance(self):
        import tempfile

        from contracts import digest, save_json
        from report36 import verify_trials
        from run_experiment import trial

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key in "123":
                trial(root, key).write_text(key)
            ids = {k: digest(trial(root, k)) for k in "123"}
            save_json(root / "ax4lab.json", {"measurements": ids})
            for k in "1234":
                train = [v for v in "123" if v != k]
                name = "B-fit" if k == "4" else "B-holdout-" + k
                (root / name).mkdir()
                save_json(
                    root / name / "model.json",
                    {
                        "calibrated_on": train,
                        "metadata": {"train_sha256": [ids[t] for t in train]},
                    },
                )
            verify_trials(root, root)
            trial(root, "2").write_text("changed")
            with self.assertRaises(ValueError):
                verify_trials(root, root)

    def test_external_work(self):
        from physics_newton import audit

        d = np.linspace(0, 36, 361)
        f = 100 * d
        zeros = np.zeros_like(d)
        result = audit(d, f, 0.9 * f, zeros, zeros)
        self.assertAlmostEqual(result["work_J"], 64.8)
        self.assertFalse(audit(d, f, f, zeros, 0.02 * 0.05 * d**2)["passed"])

    def test_video_hash(self):
        import tempfile

        from contracts import render_hashes

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frames").mkdir()
            (root / "proxy.mp4").write_bytes(b"proxy")
            for i in range(185):
                (root / "frames" / f"{i:04d}.png").write_bytes(str(i).encode())
            a = render_hashes(root)
            (root / "frames/0092.png").write_bytes(b"changed")
            self.assertNotEqual(a, render_hashes(root))
