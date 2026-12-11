import unittest,math
import numpy as np
from corner_registration import register_box_corner
class CornerTests(unittest.TestCase):
 def test_disconnected_cable_fragments_are_not_one_side(self):
  rng=np.random.default_rng(5)
  side=np.c_[np.full(450,.196),-.203+np.repeat([.025,.10,.18],150)+rng.uniform(0,.008,450)]
  front=np.c_[.196-rng.uniform(.02,.19,400),np.full(400,-.203)]
  points=np.vstack([side,front])+rng.normal(0,.0004,(850,2))
  with self.assertRaises(ValueError):register_box_corner(points,[0,0,0],1)
 def test_dense_inner_trim_does_not_replace_outer_base_boundary(self):
  from pathlib import Path
  data=np.load(Path(__file__).parent/'tests/data/printer-base-internal-edge.npz')
  result=register_box_corner(data['points'],data['seed'],int(data['sign']),end_sign=int(data['end']))
  # Camera-only repeat on a stationary printer. The old fit chose an inner
  # trim diagonal (-105.6 deg), while the visible case is close to -90 deg.
  self.assertLess(abs(math.degrees(result['initial'][2])+90),3)
  self.assertLess(abs(result['initial'][0]-.872),.008)
 def test_known_size_recovers_pose_from_one_partial_corner(self):
  rng=np.random.default_rng(91)
  for sx,sy in [(1,-1),(-1,1)]:
   corner=np.array([sx*.196,sy*.203]);side=np.c_[np.full(400,corner[0]),corner[1]-sy*rng.uniform(.02,.19,400)];front=np.c_[corner[0]-sx*rng.uniform(.02,.19,400),np.full(400,corner[1])]
   points=np.vstack([side,front])+rng.normal(0,.0006,(800,2));angle=-1.51;c,s=np.cos(angle),np.sin(angle);rotation=np.array([[c,-s],[s,c]]);points=points@rotation.T+[.85,-.3]
   result=register_box_corner(points,[.84,-.32,-1.57],sx,end_sign=sy)
   np.testing.assert_allclose(result['initial'],[.85,-.3,angle],atol=.003)
 def test_single_line_does_not_determine_corner(self):
  rng=np.random.default_rng(8);points=np.c_[np.full(500,.196),rng.uniform(-.18,0,500)]
  with self.assertRaises(ValueError):register_box_corner(points,[0,0,0],1)
if __name__=='__main__':unittest.main()
