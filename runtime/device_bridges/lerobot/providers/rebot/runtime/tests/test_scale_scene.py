import numpy as np
import pytest
from types import SimpleNamespace as N
from rebot_vr_mock.scale_scene import validated_pose,localization_pose

def msg():
    return N(header=N(frame_id='world',stamp=N(sec=10,nanosec=0)),pose=N(covariance=np.diag([.000004]*3+[.0001]*3).ravel(),pose=N(position=N(x=.7,y=-.27,z=0.),orientation=N(x=0.,y=0.,z=0.,w=1.))))
def test_pose_inside_table_and_pan_follows():
    t=validated_pose(.7,-.27,0);np.testing.assert_allclose((t@np.array([.043,0,.083,1]))[:3],[.743,-.27,.083])
    with pytest.raises(ValueError):validated_pose(.85,.4,0)
    with pytest.raises(ValueError):validated_pose(.7,-.27,float('nan'))
def test_localized_pose_accepts_fresh_world_measurement():
    np.testing.assert_allclose(localization_pose(msg(),10.2),validated_pose(.7,-.27,0))
def test_rejects_stale_unknown_covariance_and_tilt():
    with pytest.raises(ValueError):localization_pose(msg(),12)
    m=msg();m.pose.covariance=np.zeros(36)
    with pytest.raises(ValueError):localization_pose(m,10.2)
    m=msg();m.pose.pose.orientation=N(x=.1,y=0.,z=0.,w=np.sqrt(.99))
    with pytest.raises(ValueError):localization_pose(m,10.2)
