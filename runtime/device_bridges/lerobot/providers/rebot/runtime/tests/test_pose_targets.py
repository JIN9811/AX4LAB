"""Direct IK result gate: no predictive Servo trajectory or global latch."""
from types import SimpleNamespace
import time
import pytest
pytest.importorskip('rclpy')
from builtin_interfaces.msg import Time
from sensor_msgs.msg import JointState
from std_msgs.msg import Header
from rebot_vr_mock.control import JointMap, Supervisor
from rebot_vr_mock.ros_node import MockSupervisor

@pytest.fixture
def gate(monkeypatch):
 monkeypatch.setattr(time,'monotonic',lambda:10.)
 sup=Supervisor()
 for s in ('left','right'):
  sup.feedback(s,10.);sup.input(s,10.,grip=False,valid=True)
 assert sup.request_mode('TELEOP',10.)
 sup.input('left',10.,grip=True,valid=True)
 return SimpleNamespace(supervisor=sup,maps={'left':JointMap(('a','b'),[(0.,3.14),(-2.8,2.8)])},
  raw={},ik_codes={'left':'idle','right':'idle'},last_rejection='',engaged_at={'left':9.8},
  get_clock=lambda:SimpleNamespace(now=lambda:SimpleNamespace(nanoseconds=100_000_000_000)))

def target(values=(.1,.2),stamp=99.98):
 return JointState(header=Header(stamp=Time(sec=int(stamp),nanosec=int((stamp-int(stamp))*1e9))),name=['a','b'],position=list(values))

def test_direct_ik_result_retains_source_time_and_named_positions(gate):
 MockSupervisor.on_ik_target(gate,'left',target())
 assert MockSupervisor.current_ik_target(gate,'left',10.)==(.1,.2)
 assert gate.raw['left'][0]==pytest.approx(9.98)

@pytest.mark.parametrize('bad',[(-.00653,.2),(float('nan'),.2),()])
def test_bad_ik_result_holds_only_its_arm_and_can_recover(gate,bad):
 MockSupervisor.on_ik_target(gate,'left',target(bad))
 assert 'left' not in gate.raw
 assert gate.supervisor.mode=='TELEOP'
 MockSupervisor.on_ik_target(gate,'left',target())
 assert MockSupervisor.current_ik_target(gate,'left',10.)==(.1,.2)

@pytest.mark.parametrize('reason',['expired','reclutch','release','input_gap'])
def test_old_or_unleased_ik_target_is_not_reused(gate,reason):
 MockSupervisor.on_ik_target(gate,'left',target())
 now=10.
 if reason=='expired':now=10.11
 if reason=='reclutch':gate.engaged_at['left']=9.99
 if reason=='release':gate.supervisor.input('left',10.,grip=False,valid=True)
 if reason=='input_gap':now=10.21
 for s in ('left','right'):gate.supervisor.feedback(s,now)
 assert MockSupervisor.current_ik_target(gate,'left',now) is None
