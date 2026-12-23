import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import torch
except ImportError:
    torch = None


@unittest.skipIf(torch is None, "run using Cosmos Python")
class PredictTest(unittest.TestCase):
    def test_gradient_and_timeline(self):
        from predict36 import CoupledProjection, clip_indices, mechanical_features
        from rom import prior

        t = torch.tensor(prior(0.21), dtype=torch.float32, requires_grad=True)
        frames = clip_indices()
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0][-1], frames[1][0])
        self.assertEqual(list(frames[0]) + list(frames[1][1:]), list(range(185)))
        p = CoupledProjection(torch.nn.Linear(16, 8), rank=2)
        p.features = mechanical_features(t, frames[0])
        y = p(torch.randn(1, 24, 2, 2, 16))
        y.square().mean().backward()
        self.assertGreater(t.grad.abs().sum().item(), 0.0)
        self.assertGreater(p.up.weight.grad.abs().sum().item(), 0.0)
        self.assertIsNone(p.base.weight.grad)

    def test_no_measured_frames(self):
        from predict36 import check_source

        with self.assertRaises(ValueError):
            check_source({"source": "utm_measured", "frames": 185})
        with self.assertRaises(ValueError):
            check_source({"source": "reduced_kinematic_proxy", "frames": 93})
