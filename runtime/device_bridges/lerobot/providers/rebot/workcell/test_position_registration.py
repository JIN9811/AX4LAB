import unittest
import numpy as np
class PositionTests(unittest.TestCase):
 def test_recovers_known_planar_transform_with_outliers(self):
  from position_registration import register_planar
  rng=np.random.default_rng(13);q=rng.uniform(-.1,.1,(1800,3));normals=np.zeros_like(q)
  for i in range(3):
   sl=slice(i*600,(i+1)*600);q[sl,i]=.1;normals[sl,i]=1
  angle=.12;c,s=np.cos(angle),np.sin(angle);rot=np.array([[c,-s,0],[s,c,0],[0,0,1]])
  observed=q@rot.T+[.035,-.02,0]+rng.normal(0,.0004,q.shape)
  observed=np.vstack([observed,rng.uniform(-.3,.3,(100,3))])
  result=register_planar(observed,q,normals,[0,0,0],max_translation=.1)
  self.assertTrue(result['accepted'],result)
  np.testing.assert_allclose(result['xy_yaw'],[.035,-.02,.12],atol=.002)
 def test_flat_surface_cannot_determine_xy_and_yaw(self):
  from position_registration import register_planar
  rng=np.random.default_rng(4);p=np.c_[rng.uniform(-.15,.15,(600,2)),np.zeros(600)];n=np.tile([0,0,1],(600,1))
  result=register_planar(p,p,n,[0,0,0]);self.assertFalse(result['accepted'])
 def test_missing_cloud_rejected(self):
  from position_registration import register_planar
  with self.assertRaises(ValueError):register_planar(np.empty((0,3)),np.empty((0,3)),np.empty((0,3)),[0,0,0])
 def test_split_fascia_does_not_tilt_toward_larger_patch(self):
  from position_registration import fascia_direction
  rng=np.random.default_rng(1);pan=np.array([0.,0.])
  upper=rng.uniform([.110,.035],[.120,.065],(90,2))
  lower=rng.uniform([.110,-.065],[.120,-.035],(120,2))
  rear=rng.uniform([-.090,-.050],[-.086,.010],(65,2))
  direction,ratio=fascia_direction(pan,[upper,lower,rear])
  self.assertLess(abs(direction[1]),.03);self.assertLess(direction[0],-.99);self.assertGreater(ratio,5)
 def test_larger_rear_blue_logo_must_not_flip_front(self):
  from position_registration import fascia_direction
  rng=np.random.default_rng(6546)
  upper=rng.uniform([.110,.035],[.120,.065],(58,2))
  lower=rng.uniform([.110,-.065],[.120,-.035],(94,2))
  rear=rng.uniform([-.081,-.067],[-.077,.067],(256,2))
  # Same LCD/rear-logo geometry under different camera/world orientations.
  for angle in (0,.6,2.8,-1.7):
   c,s=np.cos(angle),np.sin(angle);rot=np.array([[c,-s],[s,c]]);pan=np.array([.7,-.02])
   patches=[p@rot.T+pan for p in (upper,lower,rear)]
   direction,_=fascia_direction(pan,patches)
   self.assertGreater(direction@(rot@[-1.,0.]),.999)
 def test_rear_logo_alone_is_not_a_display(self):
  from position_registration import fascia_direction
  rng=np.random.default_rng(6546);rear=rng.uniform([-.081,-.067],[-.077,.067],(256,2))
  with self.assertRaisesRegex(ValueError,'표시부'):
   fascia_direction(np.zeros(2),[rear])
if __name__=='__main__':unittest.main()
