import pytest
from rebot_vr_mock.hardware_hold import HoldSession,GAINS
from test_hardware_hold import Reader,stopped_status

def test_mit_receives_jointwise_velocity_not_constant():
 r=Reader();s=HoldSession(r,stopped_status);s.start()
 velocities=[.1,-.2,.3,-.4,.05,-.06]
 s.velocity_target=velocities;s.tick(.01)
 assert [m.calls[-1][1][1] for m in r.motors[:6]]==velocities
 assert [m.calls[-1][1][2:4] for m in r.motors[:6]]==list(GAINS)
 s.stop();s.tick(.01)
 assert all(m.calls[-1][1][1]==0 for m in r.motors[:6])

def test_shutdown_removes_velocity_feedforward_without_releasing_position():
 r=Reader();s=HoldSession(r,stopped_status);s.start();s.feedforward=[0.,1.,7.,2.,0.,0.]
 s.velocity_target=[.2]*6;s.tick(.01);q=list(s.ack_target)
 s.hold_velocity()
 for i,m in enumerate(r.motors[:6]):
  assert m.calls[-1][1]==(q[i],0.,*GAINS[i],s.feedforward[i])
 assert not any(c[0]=='disable' for m in r.motors for c in m.calls)

@pytest.mark.parametrize('v',[float('nan'),3.])
def test_invalid_velocity_rejected_before_any_motor_write(v):
 r=Reader();s=HoldSession(r,stopped_status);s.start();before=[len(m.calls) for m in r.motors]
 s.velocity_target=[v]*6
 with pytest.raises(ValueError):s.tick(.01)
 assert [len(m.calls) for m in r.motors]==before
