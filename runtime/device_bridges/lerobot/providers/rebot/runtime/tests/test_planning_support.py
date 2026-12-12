import time
import pytest
from rebot_vr_mock.hardware_hold import HoldSession,GAINS
from test_hardware_hold import Reader,stopped_status
from test_no_bulk_release import node,tick,assert_no_release
from test_release_hold import vr

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'command_interpolation':'linear','command_interpolation_duration_s':1/30}],indirect=True)
def test_execute_first_tick_preserves_support_with_interpolation_and_hold(node):
 n=node
 for r in n.readers.values():r.q=[.1,.1,.1,0.,0.,0.,.3]
 n.start_motors();n.sessions['left'].target=[.3,.2,.2,0.,0.,0.]
 vr(n,allowed=False,mode='HOLD');n.lease.reference({s:[.1,.1,.1,0.,0.,0.,.025] for s in ('left','right')},time.monotonic());vr(n,allowed=True);tick(n)
 cmd=n.readers['left'].motors[0].calls[-1][1]
 assert cmd==pytest.approx((.3,0.,50.,10.,0.))
 assert n.sessions['left'].feedforward==[0.]*6
 vr(n,allowed=False);tick(n)
 assert n.readers['left'].motors[0].calls[-1][1]==pytest.approx(cmd)
 assert n.sessions['right'].feedforward==[0.]*6
 assert_no_release(n)

def test_running_reconnect_restores_feedforward_without_enable():
 r=Reader();s=HoldSession(r,lambda ids,*args:{i:2 for i in ids})
 s.resume={'target':r.q[:6],'measured':r.q[:6],'feedforward':[1.,2.,3.,0.,0.,0.]};s.start()
 assert [m.calls[-1][1][-1] for m in r.motors[:6]]==[1.,2.,3.,0.,0.,0.]
 assert all(not any(c[0]=='enable' for c in m.calls) for m in r.motors)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'command_interpolation':'linear','command_interpolation_duration_s':1/30}],indirect=True)
def test_execute_ramps_after_first_tick_without_rebasing_feedforward(node):
 n=node
 for r in n.readers.values():r.q=[.1,.1,.1,0.,0.,0.,.3]
 n.start_motors();n.sessions['left'].target=[.3,.2,.2,0.,0.,0.]
 n.sessions['left'].feedforward=[1.,2.,3.,0.,0.,0.]
 vr(n,allowed=False,mode='HOLD')
 n.lease.reference({s:[.1,.1,.1,0.,0.,0.,.025] for s in ('left','right')},time.monotonic())
 vr(n,allowed=True);tick(n)
 first=n.readers['left'].motors[0].calls[-1][1]
 assert first==pytest.approx((.3,0.,50.,10.,1.))
 n.interpolators['left'].started-=1/60
 tick(n)
 second=n.readers['left'].motors[0].calls[-1][1]
 assert .1 < second[0] < .3
 assert second[2:]==pytest.approx(first[2:])
 vr(n,allowed=False);tick(n)
 assert n.readers['left'].motors[0].calls[-1][1]==pytest.approx(second)
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'command_interpolation':'linear','command_interpolation_duration_s':1/30}],indirect=True)
def test_actual_output_accepts_inward_recovery_and_holds_on_outward_reference(node):
 from sensor_msgs.msg import JointState
 n=node
 for r in n.readers.values():r.q=[0.,-.028,.1,0.,0.,0.,.3]
 n.start_motors();vr(n,allowed=False,mode='HOLD')
 def send(q2):
  msg=JointState();msg.header.stamp=n.get_clock().now().to_msg()
  for side in ('left','right'):
   msg.name.extend([f'{side}_joint{i}' for i in range(1,7)]+[f'{side}_gripper_joint1'])
   msg.position.extend([0.,q2,.1,0.,0.,0.,.025])
  n.reference(msg)
 vr(n,allowed=True);send(-.02);tick(n)
 assert n.sessions['left'].target[1]==pytest.approx(-.028)
 n.interpolators['left'].started-=1/60;tick(n)
 last=n.sessions['left'].target[1]
 assert -.028<last<-.02
 send(-.03);tick(n)
 assert n.sessions['left'].target[1]==last
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'command_interpolation':'linear','command_interpolation_duration_s':1/30}],indirect=True)
def test_left_execute_ignores_idle_right_controller_seed(node):
 from sensor_msgs.msg import JointState
 n=node
 for r in n.readers.values():r.q=[0.,.1,.1,0.,0.,0.,.3]
 n.start_motors();n.sessions['right'].target[1]=-.02782469429075718
 right=list(n.sessions['right'].target)
 vr(n,allowed=False,mode='HOLD');vr(n,allowed=True)
 n.lease.allowed['right']=False
 msg=JointState();msg.header.stamp=n.get_clock().now().to_msg()
 for side in ('left','right'):
  msg.name.extend([f'{side}_joint{i}' for i in range(1,7)]+[f'{side}_gripper_joint1'])
  msg.position.extend([.1,.1 if side=='left' else -.028080357238650322,.1,0.,0.,0.,.025])
 n.reference(msg);tick(n)
 n.interpolators['left'].started-=1/60;tick(n)
 assert n.sessions['left'].target[0]>0
 assert n.sessions['right'].target==right
 assert_no_release(n)
