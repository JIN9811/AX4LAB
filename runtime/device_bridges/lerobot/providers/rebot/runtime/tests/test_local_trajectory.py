import math
import pytest
from rebot_vr_mock.local_trajectory import Trajectory,Playback

def path(acceleration=False):
 p=[dict(t=0.,q=[0.,.1,.1,0.,0.,0.],v=[0.]*6),dict(t=2.,q=[.3,.2,.2,-.2,.1,.2],v=[0.]*6)]
 if acceleration:
  for k in p:k['a']=[0.]*6
 return p

@pytest.mark.parametrize('acceleration',[False,True])
def test_velocity_is_derivative_of_same_position_polynomial(acceleration):
 tr=Trajectory(path(acceleration))
 for t in [.01,.17,.53,1.23,1.99]:
  q,v=tr.sample(t);eps=1e-6
  before,_=tr.sample(t-eps);after,_=tr.sample(t+eps)
  assert v==pytest.approx([(b-a)/(2*eps) for a,b in zip(before,after)],abs=1e-8)
 assert tr.sample(0)==(path()[0]['q'],[0.]*6)
 assert tr.sample(20)==(path()[-1]['q'],[0.]*6)

def test_playback_uses_elapsed_time_not_tick_count_or_arriving_packets():
 b=Playback('one',Trajectory(path()));held=path()[0]['q']
 q,v=b.sample(50.,held);assert q==held and v==[0.]*6
 for dt in [.012,.035,.11,.29,1.1]:
  q,v=b.sample(50+dt,held);expected_q,expected_v=b.trajectory.sample(dt)
  assert q==pytest.approx(expected_q);assert v==pytest.approx(expected_v)
 b.cancel();assert b.sample(52.,held)==(held,[0.]*6)
 assert b.state=='canceled'

@pytest.mark.parametrize('bad',['nan','time','shape','start_velocity','end_velocity','overshoot'])
def test_invalid_path_rejected_before_output(bad):
 p=path()
 if bad=='nan':p[1]['q'][0]=math.nan
 if bad=='time':p[1]['t']=0.
 if bad=='shape':p[1]['v']=[]
 if bad=='start_velocity':p[0]['v'][0]=3.
 if bad=='end_velocity':p[-1]['v'][0]=.1
 if bad=='overshoot':p[1]['t']=.01
 with pytest.raises(ValueError):Trajectory(p)

def test_wrong_initial_pose_rejected_and_no_motion_started():
 b=Playback('one',Trajectory(path()))
 with pytest.raises(ValueError):b.sample(1.,[.5]*6)
 assert b.started is None


def test_moveit_totg_small_nonzero_initial_derivative_is_preserved_after_hold_tick():
 p=path(True);p[0]['v'][0]=.0005;p[0]['a'][0]=.5
 t=Trajectory(p)
 assert t.sample(1e-9)[1][0]==pytest.approx(.0005,abs=1e-8)
