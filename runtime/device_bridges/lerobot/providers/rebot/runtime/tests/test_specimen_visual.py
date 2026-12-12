import numpy as np
from rebot_vr_mock.specimen_visual import attached_cloud

def test_cloud_follows_attached_frame_without_moving_background():
 points=np.array([[1.,0.,0.],[3.,0.,0.],[100.,10.,5.]])
 original=points.copy();t=np.eye(4);t[:3,3]=[.1,.2,.3]
 out=attached_cloud(points,[True,True,False],t)
 np.testing.assert_allclose(out,[[-.9,.2,.3],[1.1,.2,.3]])
 np.testing.assert_array_equal(points,original)

def test_cloud_orientation_is_carried_by_object_attachment():
 t=np.eye(4);t[:3,:3]=[[0,-1,0],[1,0,0],[0,0,1]]
 np.testing.assert_allclose(attached_cloud([[1,0,0],[3,0,0]],[True,True],t),[[0,-1,0],[0,1,0]])
