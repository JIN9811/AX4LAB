import json
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent


class ScaleMaskTests(unittest.TestCase):
    def setUp(self):
        self.data = np.load(ROOT / 'tests/data/scale-background-mask.npz')
        self.reference = np.load(ROOT / 'registration/scale-cad.npz')['points']

    def run_mask(self, world=None):
        from scale_mask import segment_body
        d = self.data
        return segment_body(d['rgb'], d['uv'], d['valid'], d['world'] if world is None else world,
                            d['initial'], json.loads(str(d['camera'])),
                            json.loads(str(d['intrinsics'])), self.reference)

    def test_recorded_background_is_removed_without_losing_body(self):
        d = self.data
        # Independently read RGB outline bounds, in the cropped image.
        xy = d['uv']
        outside = (xy[:, 0] < 18) | (xy[:, 0] > 147) | (xy[:, 1] < 31) | (xy[:, 1] > 123)
        self.assertGreater((d['old_keep'] & outside).sum(), 150)
        keep, mask = self.run_mask()
        self.assertLess((keep & outside).sum(), 10)
        self.assertGreater(keep.sum(), 8500)
        self.assertEqual(mask.shape, d['rgb'].shape[:2])

    def test_table_depth_cannot_become_scale_foreground(self):
        world = self.data['world'].copy()
        world[:, 2] = 0
        with self.assertRaises(ValueError):
            self.run_mask(world)


if __name__ == '__main__':
    unittest.main()
