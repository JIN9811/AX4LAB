import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from rebot_vr_mock.control import Clutch, Pose


def test_xyz_gain_does_not_change_rotation_or_clutch_anchor():
    origin=Pose((.2,.3,.4),(0.,0.,0.,1.))
    home=Pose((.5,-.2,.6),(0.,0.,0.,1.))
    moved=Pose((.3,.1,.45),tuple(Rotation.from_euler('xyz',[.2,-.3,.4]).as_quat()))
    baseline=Clutch();scaled=Clutch(scale=1.5)
    for c in (baseline,scaled):c.engage(origin,home)
    a,b=baseline.update(moved),scaled.update(moved)
    assert np.allclose(np.array(b.position)-home.position,1.5*(np.array(a.position)-home.position))
    assert np.allclose(a.quaternion,b.quaternion)
    assert scaled.update(origin)==home


@pytest.mark.parametrize('value',[0,-1,.49,5.01,float('nan'),float('inf')])
def test_invalid_gain_rejected(value):
    with pytest.raises(ValueError):Clutch(scale=value)


@pytest.mark.parametrize('value',[.5,1.,1.5,5.])
def test_allowed_scale_boundaries(value):
    assert Clutch(scale=value).scale==value
