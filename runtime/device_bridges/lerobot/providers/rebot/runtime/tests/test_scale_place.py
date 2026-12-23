import numpy as np
import pytest
from rebot_vr_mock.scale_place import place_targets

def cloud():
 return np.array([[x,y,z] for x in (.56,.60) for y in (.03,.07) for z in (.025,.056)])
def test_relative_height_does_not_treat_depth_bias_as_object_bottom():
 pick=np.eye(4);pick[:3,3]=[.57,.05,.037]
 final,pre=place_targets(pick,cloud(),[.75,-.33,.083],0.)
 assert final[2,3]==pytest.approx(.037+.083+.004)
 assert pre[2,3]-final[2,3]==pytest.approx(.055)
 assert np.allclose(final[:2,3],[.74,-.33])
def test_yaw_rotates_tcp_about_specimen_center_preserving_height():
 pick=np.eye(4);pick[:3,3]=[.57,.05,.037]
 final,_=place_targets(pick,cloud(),[.75,-.33,.083],-np.pi/2)
 assert np.allclose(final[:3,3],[.75,-.32,.124])
 assert np.allclose(final[:3,:3]@final[:3,:3].T,np.eye(3))
def test_oversize_specimen_rejected_before_release():
 with pytest.raises(ValueError,match='pan'):
  place_targets(np.eye(4),cloud()*3,[.75,-.33,.083],0.)
def test_nonfinite_or_nonrigid_target_rejected():
 bad=np.eye(4);bad[0,0]=2
 with pytest.raises(ValueError):place_targets(bad,cloud(),[.75,-.33,.083],0.)
 with pytest.raises(ValueError):place_targets(np.eye(4),cloud(),[float('nan'),0,.083],0.)

def test_release_rejects_combined_pitch_and_vertical_corner_penetration():
 from rebot_vr_mock.scale_place import release_geometry
 from scipy.spatial.transform import Rotation
 pick=np.eye(4);pick[:3,3]=[.57,.05,.037]
 final,_=place_targets(pick,cloud(),[.75,-.33,.083],0.)
 actual=final.copy();actual[2,3]-=.0039;actual[:3,:3]=Rotation.from_euler('x',.079).as_matrix()
 with pytest.raises(ValueError,match='bottom'):release_geometry(pick,actual,cloud(),[.75,-.33,.083])

def test_release_accepts_level_small_gap_and_fitting_footprint():
 from rebot_vr_mock.scale_place import release_geometry
 pick=np.eye(4);pick[:3,3]=[.57,.05,.037]
 final,_=place_targets(pick,cloud(),[.75,-.33,.083],-np.pi/2)
 info=release_geometry(pick,final,cloud(),[.75,-.33,.083])
 assert info['minimum_gap_m']==pytest.approx(.004)
