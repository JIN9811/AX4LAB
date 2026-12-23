"""Virtual bed calibration: height sign, outliers and persistent independent states."""
import copy,json,unittest
import numpy as np
from layout import ROOT,validate
class BedTests(unittest.TestCase):
 def test_printer_states_survive_placement_save_independently(self):
  initial=json.loads((ROOT/'layout.initial.json').read_text());data=copy.deepcopy(initial)
  for e in data['entities']:
   if e['asset']=='printer':e['state']={'bed_down_mm':200 if e['id']=='printer_left' else 220}
  result=validate(data,initial)
  states={e['id']:e.get('state') for e in result['entities'] if e['asset']=='printer'}
  self.assertEqual(states,{'printer_left':{'bed_down_mm':200},'printer_right':{'bed_down_mm':220}})
 def test_bed_plane_rejects_background_and_uses_support_reference(self):
  from bed_calibration import fit_plane,relative_height_mm,bed_down_from_height
  rng=np.random.default_rng(7)
  support=np.column_stack([rng.uniform(-.2,.2,(1500,2)),rng.normal(1.1,.001,1500)])
  bed=np.column_stack([rng.uniform(-.1,.1,(1200,2)),rng.normal(.95,.001,1200)])
  bed=np.vstack([bed,rng.uniform([-.1,-.1,.7],[.1,.1,1.2],(200,3))])
  floor=fit_plane(support);plate=fit_plane(bed)
  h=relative_height_mm(floor,plate)
  self.assertAlmostEqual(h,150,delta=.3)
  self.assertAlmostEqual(bed_down_from_height(h,342.2),192.2,delta=.3)
  self.assertGreater(plate['inlier_fraction'],.8)
 def test_rejected_measurement_cannot_apply(self):
  from calibrate_beds import apply_virtual
  with self.assertRaises(ValueError):apply_virtual({'accepted':False},'http://invalid.local')
 def test_invalid_bed_state_rejected(self):
  initial=json.loads((ROOT/'layout.initial.json').read_text())
  for q in [float('nan'),-1,261,True]:
   data=copy.deepcopy(initial)
   next(e for e in data['entities'] if e['id']=='printer_left')['state']={'bed_down_mm':q}
   with self.assertRaises(ValueError):validate(data,initial)
 def test_no_silent_clamp(self):
  from bed_calibration import bed_down_from_height
  with self.assertRaises(ValueError):bed_down_from_height(30,342.2)
 def test_invalid_plane_rejected(self):
  from bed_calibration import fit_plane
  with self.assertRaises(ValueError):fit_plane(np.zeros((10,3)))
if __name__=='__main__':unittest.main()
