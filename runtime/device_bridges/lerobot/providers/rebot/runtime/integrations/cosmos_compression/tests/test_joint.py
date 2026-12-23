import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import torch
except ImportError:
    torch = None


@unittest.skipIf(torch is None, "requires Torch")
class Joint(unittest.TestCase):
    def test_physics_loss_reaches_gate(self):
        from joint import curve_loss, update_theta
        from predict36 import CoupledProjection
        from rom import prior

        head = CoupledProjection(torch.nn.Linear(8, 4))
        theta = torch.tensor(prior(0.21), dtype=torch.float32)
        calc = update_theta(head, theta)
        grid = torch.linspace(0.0, 36.0, 361)
        loss = curve_loss(calc, [(grid, grid * 10)])
        loss.backward()
        self.assertGreater(head.gate.weight.grad.norm().item(), 0.0)
        for v in head.parameters():
            if v.grad is not None:
                self.assertTrue(v.grad.isfinite().all())

    def test_initial_only(self):
        from initial_only import seed_clips
        start=torch.randn(1,16,1,8,8)
        z1,z2=seed_clips(start)
        torch.testing.assert_close(z1[:,:,:1],start)
        self.assertTrue(torch.count_nonzero(z1[:,:,1:])==0)
        self.assertTrue(torch.count_nonzero(z2)==0)
        with self.assertRaises(ValueError):
            seed_clips(torch.cat([start,start],dim=2))
