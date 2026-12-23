import pytest
from rebot_vr_mock.gravity_feedforward import GravityBlend

def test_enter_from_existing_torque_and_reach_gravity_without_step():
 b=GravityBlend(.5);old=[0.,-.3,0.,0.,0.,0.];g=[0.,1.5,7.,2.,0.,0.]
 b.update('left',g,10.)
 assert b.step('left',old,10.)==old
 b.update('left',g,10.25)
 mid=b.step('left',old,10.25)
 assert mid==pytest.approx([(a+c)/2 for a,c in zip(old,g)])
 b.update('left',g,10.5)
 assert b.step('left',mid,10.5)==g

def test_stale_or_invalid_gravity_never_replaces_last_support():
 b=GravityBlend(.5);old=[0.,1.,7.,2.,0.,0.]
 b.update('left',old,10.);assert b.step('left',old,10.)==old
 with pytest.raises(ValueError):b.step('left',old,10.11)
 with pytest.raises(ValueError):b.update('left',[0.,0.,float('nan'),0.,0.,0.],10.12)
 with pytest.raises(ValueError):b.update('left',[0.,0.,37.,0.,0.,0.],10.12)
 assert old==[0.,1.,7.,2.,0.,0.]

def test_reconnect_starts_at_retained_feedforward_not_zero():
 b=GravityBlend(.5);old=[0.,1.,7.,2.,0.,0.]
 b.update('right',[0.,1.2,7.2,2.1,0.,0.],20.)
 assert b.step('right',old,20.)==old
