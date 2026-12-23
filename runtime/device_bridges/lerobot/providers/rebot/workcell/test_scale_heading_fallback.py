import unittest
from unittest.mock import patch
import numpy as np
from position_measurement import scale_heading_or_retained

class RetainedScaleHeadingTests(unittest.TestCase):
 def test_missing_straight_edges_retains_saved_angle_not_blue_patch(self):
  saved=.4;coarse=np.array([0.,1.])
  with patch('position_measurement.estimate_heading',side_effect=ValueError('no visible edges')):
   direction,detail=scale_heading_or_retained(None,None,None,[.7,0],coarse,[.65,0,saved],None)
  np.testing.assert_allclose(direction,[np.cos(saved),np.sin(saved)])
  self.assertFalse(detail['observed']);self.assertEqual(detail['method'],'retained_saved_heading')
 def test_measured_direction_preserves_pan_when_root_is_reconstructed(self):
  angle=1.1;measured=np.array([np.cos(angle),np.sin(angle)]);pan=np.array([.7,-.03])
  with patch('position_measurement.estimate_heading',return_value=(measured,{'method':'rgb_parallel_fascia_edges'})):
   direction,detail=scale_heading_or_retained(None,None,None,pan,[1,0],[0,0,0],None)
  root=pan-.043*direction
  np.testing.assert_allclose(root+.043*direction,pan,atol=1e-12)
  np.testing.assert_allclose(direction,measured);self.assertTrue(detail['observed'])
if __name__=='__main__':unittest.main()
