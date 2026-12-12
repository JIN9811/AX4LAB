import json,unittest
import numpy as np
from layout import ROOT
from scene_data import snapshot
class SceneTests(unittest.TestCase):
 def test_child_world_frame_and_bed_are_separate(self):
  d=json.loads((ROOT/'layout.json').read_text());s=snapshot(d);e={x['id']:x for x in s['entities']}
  self.assertEqual(s['revision'],d['revision'])
  # Printer support plane is desk-local 748mm, transformed to world.
  desk=np.array(e['desk']['world_transform']);p=np.r_[np.array(e['printer_left']['xyz_mm'])/1000,1]
  np.testing.assert_allclose(np.array(e['printer_left']['world_transform'])[:3,3],(desk@p)[:3])
  self.assertAlmostEqual(e['printer_left']['bed_offset_m'],(260-e['printer_left']['state']['bed_down_mm'])/1000)
  self.assertEqual(len(e),9)
if __name__=='__main__':unittest.main()
