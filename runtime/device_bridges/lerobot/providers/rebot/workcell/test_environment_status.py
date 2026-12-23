import sys,unittest
import numpy as np
from layout import ROOT
from paths import RUNTIME_ROOT
sys.path.insert(0,str(RUNTIME_ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.ax4lab_layout import synchronization_state
from scene_data import validate_fixed_mounts
class StatusTests(unittest.TestCase):
 def test_pending_utm_geometry_never_acks(self):
  state,_=synchronization_state(20,20,{'layout_revision':20},{'layout_revision':20,'applied':False,'gap_mm':None})
  self.assertEqual(state,'pending')
 def test_source_failure_overrides_previous_success(self):
  scale={'layout_revision':20};utm={'layout_revision':20,'applied':True,'gap_mm':30}
  self.assertEqual(synchronization_state(20,20,scale,utm)[0],'connected')
  self.assertEqual(synchronization_state(20,20,scale,utm,'source offline')[0],'disconnected')
 def test_repositioned_mount_requires_model_reload(self):
  expected={'left_arm':np.eye(4)};t=np.eye(4);t[0,3]=.01
  with self.assertRaisesRegex(ValueError,'reload'):validate_fixed_mounts([{'id':'left_arm','world_transform':t}],expected)
  validate_fixed_mounts([{'id':'left_arm','world_transform':np.eye(4)}],expected)
if __name__=='__main__':unittest.main()
