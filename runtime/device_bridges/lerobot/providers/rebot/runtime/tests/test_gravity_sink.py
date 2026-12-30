import time
import pytest
from test_no_bulk_release import node,tick,assert_no_release
from sensor_msgs.msg import JointState

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_gravity_changes_only_feedforward_then_freezes_on_source_loss(node,monkeypatch):
 n=node;monkeypatch.setattr(n,'count_publishers',lambda topic:1)
 n.start_motors();held={s:list(o.target) for s,o in n.sessions.items()}
 gains={s:o.gains for s,o in n.sessions.items()}
 msg=JointState();msg.header.stamp=n.get_clock().now().to_msg()
 for side in ('left','right'):
  msg.name.extend([f'{side}_joint{i}' for i in range(1,7)]);msg.position.extend([0.]*6);msg.effort.extend([0.,1.5,7.,2.,0.,0.])
 n.gravity_reference(msg);tick(n)
 assert n.sessions['left'].feedforward==[0.]*6
 for side,(stamp,old) in list(n.gravity.starts.items()):n.gravity.starts[side]=(stamp-.5,old)
 n.gravity_reference(msg);tick(n)
 for side in ('left','right'):
  assert n.sessions[side].target==held[side]
  assert n.sessions[side].feedforward==[0.,1.5,7.,2.,0.,0.]
  for i,m in enumerate(n.readers[side].motors[:6]):
   assert m.calls[-1][1][2:4]==gains[side][i]
 n.gravity.samples={};tick(n);tick(n)
 assert not n.fault and not n.hold_requested
 assert set(n.gravity_waiting)=={'left','right'}
 assert n.sessions['left'].feedforward==[0.,1.5,7.,2.,0.,0.]
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_initial_motor_query_waits_for_first_fresh_gravity_without_latching_fault(node,monkeypatch):
 n=node;monkeypatch.setattr(n,'count_publishers',lambda topic:1)
 n.start_motors();tick(n)
 assert not n.fault
 assert n.sessions['left'].feedforward==[0.]*6
 assert not n.gravity_ready()

def test_saved_gravity_cannot_silently_become_constant_torque_on_restart(tmp_path):
 import json
 from types import SimpleNamespace as NS
 from test_no_bulk_release import sink
 state=tmp_path/'state.json'
 (tmp_path/'motor-hold-targets.json').write_text(json.dumps(dict(side_schema=sink.SIDE_SCHEMA,adapter_serials=sink.SERIALS,arms={'left':{}},gravity_compensation=True)))
 n=NS(args=NS(state_file=str(state)),resume_targets={})
 with pytest.raises(RuntimeError,match='constant torque'):sink.MotorSink.load_control_state(n)
 n.args.gravity_compensation=True;sink.MotorSink.load_control_state(n)
 n.args.gravity_compensation=False;n.args.command='torque-off';sink.MotorSink.load_control_state(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_confirmed_both_reset_discards_previous_gravity_session(node,monkeypatch):
 from types import SimpleNamespace as NS
 from test_no_bulk_release import sink
 n=node
 monkeypatch.setattr(sink,'read_running_modes',lambda *a,**kw:{i:0 for i in range(1,8)})
 for r in n.readers.values():
  for motor in r.motors:motor.clear_error=lambda:None
 for side in ('left','right'):
  n.gravity.update(side,[0.,1.,2.,0.,0.,0.],time.monotonic()-.5)
  n.gravity.starts[side]=(time.monotonic()-10,[0.]*6)
 response=n.reset_errors('both',None,NS())
 assert response.success
 assert not n.gravity.starts
 assert not n.gravity.samples
 n.start_motors();tick(n)
 assert not n.fault
 assert not n.gravity_ready()
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
@pytest.mark.parametrize('selected',['left','right','both'])
def test_explicit_reenable_waits_for_new_gravity_sample_only_on_restarted_arms(node,monkeypatch,selected):
 from types import SimpleNamespace as NS
 n=node;monkeypatch.setattr(n,'count_publishers',lambda topic:1)
 n.start_motors()
 for side in ('left','right'):
  n.gravity.starts[side]=(time.monotonic()-10,[0.]*6)
  n.gravity.update(side,[0.,1.5,7.,2.,0.,0.],time.monotonic()-.414)
 old_starts=dict(n.gravity.starts)
 assert n.manual_torque(selected,NS(data=False),NS()).success
 # The real enable transaction serializes ROS callbacks for ~414ms. Its
 # previous session's sample must not be treated as running-source loss.
 assert n.manual_torque(selected,NS(data=True),NS()).success
 restarted=('left','right') if selected=='both' else (selected,)
 for side in ('left','right'):
  if side not in restarted:
   assert n.gravity.starts[side]==old_starts[side]
   n.gravity.update(side,[0.,1.5,7.,2.,0.,0.],time.monotonic())
 tick(n)
 assert not n.fault
 assert not n.gravity_ready()
 for side in restarted:
  assert n.sessions[side].feedforward==[0.]*6
 for side in ('left','right'):
  n.gravity.update(side,[0.,1.5,7.,2.,0.,0.],time.monotonic())
 tick(n)
 for side in restarted:
  assert n.sessions[side].feedforward==[0.]*6  # No stale full-torque step.
 for side,(stamp,old) in list(n.gravity.starts.items()):
  n.gravity.starts[side]=(stamp-.5,old)
 tick(n)
 assert n.gravity_ready() and not n.fault
 for side in restarted:
  assert n.sessions[side].feedforward==[0.,1.5,7.,2.,0.,0.]

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_repeated_on_cannot_reset_running_gravity_staleness_guard(node,monkeypatch):
 from types import SimpleNamespace as NS
 n=node;monkeypatch.setattr(n,'count_publishers',lambda topic:1)
 n.start_motors()
 for side in ('left','right'):
  n.gravity.starts[side]=(time.monotonic()-10,[0.]*6)
  n.gravity.update(side,[0.,1.5,7.,2.,0.,0.],time.monotonic()-.414)
 assert n.manual_torque('both',NS(data=True),NS()).success
 was_hold=n.hold_requested
 tick(n)
 assert not n.fault and n.hold_requested==was_hold
 assert set(n.gravity_waiting)=={'left','right'}
 assert not n.gravity_ready()
 assert_no_release(n)


class QueuedGravity:
 def __init__(self):self.reply=None;self.requests=[]
 def poll(self):
  result=self.reply;self.reply=None;return result
 def submit(self,positions,sampled):
  self.requests.append((dict(positions),sampled));return True
 def close(self):pass

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_reply_arriving_during_motor_read_is_consumed_before_mit(node):
 n=node;n.start_motors();n.gravity_ipc=QueuedGravity()
 old=[0.,1.,2.,0.,0.,0.];new=[0.,1.5,3.,0.,0.,0.]
 for side in ('left','right'):
  n.sessions[side].feedforward=list(old)
  n.gravity.starts[side]=(time.monotonic()-10,old)
  n.gravity.update(side,old,time.monotonic()-.107)
 read=n.readers['left'].read
 def reply_during_read():
  q=read();n.gravity_ipc.reply=(new*2,time.monotonic()-.02);return q
 n.readers['left'].read=reply_during_read
 tick(n)
 assert n.sessions['left'].feedforward==new
 assert not n.fault
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_measured_pose_is_submitted_before_its_arm_sends_without_waiting_for_other_arm(node):
 import threading
 n=node;n.start_motors();n.gravity_ipc=QueuedGravity();tick(n)
 prior=n.gravity_ipc.requests[-1][1];n.gravity_ipc.requests.clear()
 n.readers['right'].q[0]=.21
 sent=threading.Event();order=[];read=n.readers['left'].read
 def slow_left():
  sent.wait(.2);order.append('left_read');return read()
 n.readers['left'].read=slow_left
 motor=n.readers['right'].motors[0];send=motor.send_mit
 def right_send(*a):
  order.append('right_send');sent.set()
  assert n.gravity_ipc.requests,'new pose must be submitted before MIT'
  positions,sampled=n.gravity_ipc.requests[-1]
  assert positions['right_joint1']==.21
  assert sampled>=prior and sampled<time.monotonic()
  return send(*a)
 motor.send_mit=right_send
 tick(n)
 assert not n.fault
 assert order.index('right_send')<order.index('left_read')
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_source_loss_retains_support_cancels_old_path_and_fresh_input_needs_no_motor_reset(node,monkeypatch):
 from rebot_vr_mock.local_trajectory import Trajectory,Playback
 n=node;monkeypatch.setattr(n,'count_publishers',lambda _:1);n.start_motors()
 held={side:list(o.target) for side,o in n.sessions.items()};old=[0.,1.,2.,0.,0.,0.]
 for side in ('left','right'):
  session=n.sessions[side];session.feedforward=list(old);session.velocity_target=[.2]*6
  n.gravity.starts[side]=(time.monotonic()-10,old)
  n.gravity.update(side,old,time.monotonic()-.107)
  b=Playback(side,Trajectory([dict(t=0,q=held[side],v=[0.]*6),dict(t=1,q=held[side],v=[0.]*6)]))
  b.sample(time.monotonic(),held[side]);n.local_buffers[side]=b
 tick(n)
 assert not n.fault and not n.hold_requested
 assert not n.gravity_ready()
 for side in ('left','right'):
  assert n.local_buffers[side].state=='canceled'
  assert n.sessions[side].target==held[side]
  assert n.sessions[side].feedforward==old
  assert n.sessions[side].ack_velocity==[0.]*6
  n.gravity.update(side,old,time.monotonic())
 tick(n)
 assert n.gravity_ready() and not n.fault and not n.gravity_waiting
 assert all(b.state=='canceled' for b in n.local_buffers.values())
 assert_no_release(n)

@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True,'command_interpolation':'linear'}],indirect=True)
def test_streamed_moveit_targets_cannot_resume_old_execute_after_gravity_recovers(node,monkeypatch):
 from test_release_hold import vr
 n=node;monkeypatch.setattr(n,'count_publishers',lambda _:1);n.start_motors()
 old=[0.,1.,2.,0.,0.,0.]
 for side in ('left','right'):
  n.gravity.starts[side]=(time.monotonic()-10,old)
  n.gravity.update(side,old,time.monotonic())
 tick(n);held={s:list(x.target) for s,x in n.sessions.items()}
 vr(n,allowed=False,mode='HOLD')
 vr(n,allowed=True)
 n.lease.reference({s:[.2,.1,.1,0.,0.,0.,.025] for s in ('left','right')},time.monotonic())
 n.gravity.samples.clear();tick(n)
 for s in ('left','right'):n.gravity.update(s,old,time.monotonic())
 tick(n)
 assert not n.gravity_ready(),'the active Execute must see the canceled/not-ready state'
 assert not n.fault
 for s in ('left','right'):assert n.sessions[s].target==held[s]
 vr(n,allowed=False);tick(n)
 assert n.gravity_ready()
 vr(n,allowed=True);tick(n)
 assert n.tracking['left']
 assert n.sessions['left'].target==held['left']  # usual first-tick retained support
 assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
@pytest.mark.parametrize('opening',[-.02,4.751505613327026])
@pytest.mark.parametrize('was_tracking',[False,True])
def test_gravity_wait_keeps_signed_gripper_hold_without_reissuing_it_as_command(node,monkeypatch,opening,was_tracking):
 n=node;monkeypatch.setattr(n,'count_publishers',lambda _:1)
 for reader in n.readers.values():reader.q[6]=opening
 n.start_motors()
 for side in ('left','right'):
  n.grippers[side].tracking=was_tracking
  n.readers[side].q[6]=opening-.01
 n.gravity.samples.clear();tick(n)
 assert not n.fault and not n.hold_requested
 for side in ('left','right'):
  assert n.grippers[side].target==opening
  assert n.grippers[side].ack_target==opening
  assert not n.grippers[side].tracking
  n.gravity.starts[side]=(time.monotonic()-10,[0.]*6)
  n.gravity.update(side,[0.]*6,time.monotonic())
 tick(n)
 assert not n.fault and n.gravity_ready()
 assert all(g.target==opening for g in n.grippers.values())
 assert_no_release(n)


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True}],indirect=True)
def test_gravity_age_uses_clock_inside_snapshot_lock(node,monkeypatch):
 from contextlib import contextmanager
 now = [12.]
 @contextmanager
 def published_while_waiting():
  now[0] += .005
  yield
 node.gravity_lock = published_while_waiting()
 node.gravity_rearm.clear()
 sides=('left','right')
 node.gravity.starts={s:(0.,[0.]*6) for s in sides}
 node.gravity.samples={s:([0.]*6,12.004 if s=='left' else 11.89) for s in sides}
 with monkeypatch.context() as patch:
  patch.setattr(time,'monotonic',lambda:now[0])
  assert node.gravity_ready_by_side()=={'left':True,'right':False}
