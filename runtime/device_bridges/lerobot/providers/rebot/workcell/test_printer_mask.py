import unittest
import numpy as np
from printer_mask import connected_body,scale_exclusion


class PrinterMaskTests(unittest.TestCase):
    def test_disconnected_wire_is_removed_but_body_preserved(self):
        rng=np.random.default_rng(61)
        body=rng.uniform([0,0,.02],[.10,.12,.07],(2000,3))
        wire=rng.uniform([.20,0,.02],[.24,.002,.022],(200,3))
        result=connected_body(np.vstack([body,wire]))
        self.assertEqual(len(result),len(body))
        self.assertLess(result[:,0].max(),.11)

    def test_scale_mask_does_not_remove_printer_above_it(self):
        detection={'icp_mask':{'foreground_contours_pixels':[[[10,10],[30,10],[30,30],[10,30]]]}}
        mask=scale_exclusion((50,50,3),np.array([[20,20],[20,20],[45,45]]),np.array([.05,.2,.05]),detection)
        np.testing.assert_array_equal(mask,[True,False,False])
