"""ROS message/control contract tests; fake clients only, never hardware."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import threading
import unittest
import numpy as np
spec=importlib.util.spec_from_file_location('search_tool',Path(__file__).resolve().parents[1]/'tools/grasp_search.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Tests(unittest.TestCase):
 def test_recovery_rejection_is_visible_and_never_starts_motion(self):
  warnings=[]
  n=NS(get_logger=lambda:NS(warning=warnings.append),lock=threading.RLock(),busy=False,recovery_required=True,phase='EDITED',detail='Preview required')
  ok,msg=m.Search.command(n,'pick')
  self.assertFalse(ok);self.assertEqual(n.phase,'RECOVERY_REQUIRED')
  self.assertEqual(n.detail,msg);self.assertIn('rebot-planning start',msg);self.assertTrue(warnings)
 def test_region_edit_cannot_hide_recovery_lock(self):
  f=NS(event_type=1,POSE_UPDATE=1,pose=NS(position=NS(x=.5,y=0.),orientation=NS(x=0.,y=0.,z=0.,w=1.)))
  n=NS(lock=threading.RLock(),busy=False,recovery_required=True,region=m.Region(),gate=m.PreviewGate(),clear_candidates=lambda:None,
       server=NS(setPose=lambda *a:None,applyChanges=lambda:None),region_transform=lambda:np.eye(4),phase='RECOVERY_REQUIRED',detail='restore planning')
  m.Search.edit(n,f)
  self.assertEqual(n.phase,'RECOVERY_REQUIRED');self.assertEqual(n.detail,'restore planning');self.assertEqual(n.region.x,.5)
 def test_request_is_left_only(self):
  r=m.request(np.eye(4));self.assertEqual(r.group_name,'left_arm');self.assertEqual(r.goal_constraints[0].position_constraints[0].link_name,'left_tcp');self.assertFalse(r.path_constraints.joint_constraints)
 def test_start_without_preview_rejected(self):
  n=NS(get_logger=lambda:NS(warning=lambda msg:None),lock=threading.RLock(),busy=False,recovery_required=False,state=lambda **kw:({}, {'left_joint1':0}),gate=m.PreviewGate(),region=m.Region())
  ok,msg=m.Search.command(n,'start');self.assertFalse(ok);self.assertIn('Preview missing',msg)
 def test_stop_idle_does_not_touch_hold(self):
  n=NS(lock=threading.RLock(),busy=False,stop_event=threading.Event(),gate=m.PreviewGate(),goal=None,moving=False)
  self.assertTrue(m.Search.command(n,'stop')[0]);self.assertTrue(n.stop_event.is_set())
 def test_stop_motion_cancels_and_holds(self):
  calls=[];n=NS(lock=threading.RLock(),busy=True,stop_event=threading.Event(),gate=m.PreviewGate(),goal=NS(cancel_goal_async=lambda:calls.append('cancel')),moving=True,hold=NS(call_async=lambda r:calls.append('hold')))
  m.Search.command(n,'stop');self.assertEqual(calls,['cancel','hold'])
 def test_settle_waits_for_tracking_status(self):
  count=[0]
  def state():
   count[0]+=1
   return ({'enabled':True,'gravity_ready':True,'tracking':{'left':count[0]<3}}, {'left_joint1':0.,'right_joint1':0.})
  n=NS(stop_event=threading.Event(),state=state)
  m.Search.settle(n,{'right_joint1':0.});self.assertGreater(count[0],3)
 def test_late_accepted_goal_canceled(self):
  calls=[];pending=NS(add_done_callback=lambda cb:calls.append(cb))
  def timeout(*a,**kw):raise RuntimeError('timeout')
  n=NS(move=NS(wait_for_server=lambda **kw:True,send_goal_async=lambda g:pending),await_future=timeout,hold=NS(call_async=lambda r:calls.append('hold')),wait_wrist_ready=lambda:None,stop_event=threading.Event())
  with self.assertRaises(RuntimeError):m.Search.execute(n,np.eye(4),{})
  calls[0](NS(result=lambda:NS(accepted=True,cancel_goal_async=lambda:calls.append('cancel'))))
  self.assertEqual(calls[1:],['cancel'])

class TerminalHoldTests(unittest.TestCase):
 def test_terminal_failure_clears_moving_after_idle_confirmation(self):
  result=NS(status=6,result=NS(error_code=NS(val=-4)))
  future=NS(done=lambda:True,result=lambda:result)
  goal=NS(accepted=True,get_result_async=lambda:future)
  n=NS(move=NS(wait_for_server=lambda **kw:True,send_goal_async=lambda g:None),await_future=lambda *a,**kw:goal,
       stop_event=threading.Event(),log=lambda *a,**kw:None,confirm_stopped=lambda right:None,wait_wrist_ready=lambda:None)
  with self.assertRaisesRegex(RuntimeError,'move failed'):m.Search.execute(n,np.eye(4),{})
  self.assertFalse(n.moving);self.assertIsNone(n.goal)
 def test_unconfirmed_motion_keeps_global_hold_fallback(self):
  result=NS(status=6,result=NS(error_code=NS(val=-4)));future=NS(done=lambda:True,result=lambda:result)
  goal=NS(accepted=True,get_result_async=lambda:future)
  def fail(right):raise RuntimeError('still moving')
  n=NS(move=NS(wait_for_server=lambda **kw:True,send_goal_async=lambda g:None),await_future=lambda *a,**kw:goal,
       stop_event=threading.Event(),log=lambda *a,**kw:None,confirm_stopped=fail,wait_wrist_ready=lambda:None)
  with self.assertRaises(RuntimeError):m.Search.execute(n,np.eye(4),{})
  self.assertTrue(n.moving)

class FreshIdleTests(unittest.TestCase):
 def test_old_idle_and_new_tracking_do_not_confirm_stop(self):
  calls=[]
  def state():
   calls.append(1)
   return ({'enabled':True,'gravity_ready':True,'timestamp':m.time.time()+1 if len(calls)>1 else 0,
            'tracking':{'left':len(calls)==2,'right':False}}, {})
  m.Search.confirm_stopped(NS(stop_event=threading.Event(),state=state),{})
  self.assertEqual(len(calls),3)
 def test_missing_tracking_side_not_accepted(self):
  calls=[]
  def state():
   calls.append(1)
   return ({'enabled':True,'gravity_ready':True,'timestamp':m.time.time()+1,
            'tracking':{'left':False} if len(calls)==1 else {'left':False,'right':False}}, {})
  m.Search.confirm_stopped(NS(stop_event=threading.Event(),state=state),{})
  self.assertEqual(len(calls),2)

class PickModelTests(unittest.TestCase):
 def test_cartesian_start_uses_retained_arm_and_measured_fingers(self):
  from grasp_pick import PickMixin
  from moveit_msgs.msg import RobotState
  state=RobotState();state.joint_state.name=['left_joint1','left_gripper_joint1','left_gripper_joint2']
  state.joint_state.position=[.38,0.,0.]
  node=NS(pick_held=(m.time.monotonic(),{'left_joint1':.4}),pick_check=lambda:({},dict(left_joint1=.38,left_gripper_joint1=.047,left_gripper_joint2=.047)))
  out=PickMixin.pick_live_start(node,state)
  self.assertEqual(list(out.joint_state.position),[.4,.047,.047])

class ResumeLiftTests(unittest.TestCase):
 def test_empty_gripper_cannot_resume(self):
  from grasp_pick import PickMixin
  node=NS(state=lambda ready:({'raw':{'left':[0.]*7}},{}))
  with self.assertRaisesRegex(RuntimeError,'closed/empty'):PickMixin.resume_pick_lift(node)
 def test_unattached_object_cannot_resume(self):
  from grasp_pick import PickMixin
  from moveit_msgs.msg import RobotState
  node=NS(state=lambda ready:({'raw':{'left':[0.]*6+[1.]}},{}),pick_scene=None,
          pick_service=lambda *a:NS(scene=NS(robot_state=RobotState())))
  with self.assertRaisesRegex(RuntimeError,'Expected one specimen'):PickMixin.resume_pick_lift(node)

if __name__=='__main__':unittest.main()


def test_concurrent_stop_and_worker_cleanup_share_one_hold():
    calls=[]
    future=object()
    node=NS(lock=threading.RLock(),busy=True,stop_event=threading.Event(),gate=m.PreviewGate(),
            goal=NS(cancel_goal_async=lambda:calls.append('cancel')),moving=True,
            hold=NS(call_async=lambda r:calls.append('hold') or future))
    m.Search.command(node,'stop')
    assert m.request_motion_stop(node) is future
    assert calls==['cancel','hold']


def test_terminal_feedback_does_not_consult_ui_surface_state():
    import time
    node=NS(stop_event=threading.Event(),state=lambda:(_ for _ in ()).throw(RuntimeError("surface changed")),
            motor_feedback=lambda: (dict(timestamp=time.time()+.001,enabled=True,gravity_ready=True,
                                          tracking=dict(left=False,right=False)),{}))
    m.Search.confirm_stopped(node,{})
