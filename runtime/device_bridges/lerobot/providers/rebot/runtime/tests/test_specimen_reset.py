import unittest,tempfile,threading
from pathlib import Path
from types import SimpleNamespace as N
from moveit_msgs.msg import PlanningScene,PlanningSceneComponents,AttachedCollisionObject,CollisionObject
from specimen_reset import SpecimenReset,SPECIMEN,find_specimen

class Tests(unittest.TestCase):
 def test_new_prepare_after_canceled_solve_consumes_only_the_previous_stop(self):
  stop=threading.Event();stop.set()
  def prepare(**opts):
   self.assertTrue(opts['preparing'])
   self.assertFalse(stop.is_set())
   stop.set()
   return True
  n=N(lock=threading.RLock(),busy=True,moving=False,goal=None,recovery_required=False,
      point_release_pending=False,phase='CANCELED',stop_event=stop,reset_specimen=prepare,publish=lambda:None)
  self.assertFalse(SpecimenReset.complete_specimen(n,None,N(success=False),preparing=True).success)
  self.assertTrue(stop.is_set())
  n.busy=False
  self.assertTrue(SpecimenReset.complete_specimen(n,None,N(success=False),preparing=True).success)
  self.assertTrue(stop.is_set())

 def test_cleanup_queries_only_names_and_attachments_not_environment_meshes(self):
  world=PlanningScene();world.world.collision_objects=[CollisionObject(id=SPECIMEN)]
  n,calls=self.node([world,PlanningScene()]);requests=[];service=n.pick_service
  n.pick_planner=N(status=lambda:dict(ready=True),lock=threading.Lock(),
                   scene=lambda:self.fail('cleanup requested the whole planning scene'))
  def query(client,req):
   if client=='get':requests.append(req.components.components)
   return service(client,req)
  n.pick_service=query
  self.assertTrue(SpecimenReset.reset_specimen(n,released_only=True))
  self.assertEqual(len(requests),2)
  self.assertTrue(all(bits&PlanningSceneComponents.WORLD_OBJECT_NAMES for bits in requests))
  self.assertFalse(any(bits&PlanningSceneComponents.WORLD_OBJECT_GEOMETRY for bits in requests))

 def test_manual_reset_service_allows_interrupted_attachment_cleanup_without_motion(self):
  calls=[]
  n=N(lock=threading.RLock(),stop_event=threading.Event(),busy=False,moving=False,goal=None,recovery_required=True,point_release_pending=True,
      reset_specimen=lambda **kw:calls.append(('reset',kw)),publish=lambda:calls.append('publish'))
  result=SpecimenReset.reset_specimen_service(n,None,N(success=False))
  self.assertTrue(result.success);self.assertEqual(calls,[('reset',{}),'publish'])
  self.assertFalse(n.busy);self.assertTrue(n.recovery_required)

 def test_automatic_completion_removes_released_specimen_and_old_grasp_state(self):
  world=PlanningScene();world.world.collision_objects=[CollisionObject(id=SPECIMEN),CollisionObject(id='table')]
  empty=PlanningScene();empty.world.collision_objects=[CollisionObject(id='table')]
  n,calls=self.node([world,empty]);n.scene_has_payload=False;n.specimen_world=object();n.specimen_model=object()
  n.prepared_continuations={'old':'plan'};n.reports=[1];n.preview_paths=[1]
  tracking=n.a.output/'tracking.enabled';tracking.write_text('keep')
  self.assertTrue(SpecimenReset.reset_specimen(n,released_only=True))
  self.assertIsNone(n.specimen_world);self.assertIsNone(n.specimen_model)
  self.assertFalse(n.scene_has_payload);self.assertFalse(n.prepared_continuations)
  self.assertFalse(n.reports);self.assertFalse(n.preview_paths)
  self.assertEqual(tracking.read_text(),'keep');self.assertEqual(n.scene_points,[[2]])

 def test_successful_held_return_keeps_attachment_for_future_transport(self):
  scene=PlanningScene();attached=AttachedCollisionObject();attached.link_name='left_tcp';attached.object.id=SPECIMEN
  scene.robot_state.attached_collision_objects=[attached]
  n,calls=self.node([scene]);n.attached_visual=object();held=n.attached_visual
  self.assertFalse(SpecimenReset.reset_specimen(n,released_only=True))
  self.assertIs(n.attached_visual,held);self.assertEqual(calls,[])

 def test_completion_rejects_interrupted_or_active_work_without_clearing_payload(self):
  for flags in ({'busy':True},{'recovery_required':True},{'point_release_pending':True},{'moving':True}):
   n,calls=self.node([]);n.lock=threading.RLock();n.busy=n.moving=n.recovery_required=n.point_release_pending=False;n.goal=None
   for key,value in flags.items():setattr(n,key,value)
   result=SpecimenReset.complete_specimen(n,None,N(success=False))
   self.assertFalse(result.success);self.assertFalse(calls)

 def test_completion_service_uses_released_only_and_reports_held_return(self):
  for removed in (True,False):
   calls=[]
   n=N(lock=threading.RLock(),busy=False,moving=False,goal=None,recovery_required=False,point_release_pending=False,
       reset_specimen=lambda **kw:(calls.append(kw),removed)[1],publish=lambda:calls.append('publish'))
   result=SpecimenReset.complete_specimen(n,None,N(success=False))
   self.assertTrue(result.success);self.assertEqual(calls,[{'released_only':True},'publish'])
   self.assertIn('cleared' if removed else 'retained',result.message)

 def node(self,scenes,tracking=False):
  calls=[]
  def service(client,req):
   if client=='get':return N(scene=scenes.pop(0))
   calls.append(req.scene);return N(success=True)
  n=N(a=N(output=Path(tempfile.mkdtemp())),state=lambda:({'tracking':{'left':tracking}},{}),specimen_generation=0,pick_scene='get',pick_apply='apply',pick_service=service,
      clear_candidates=lambda:calls.append('clear'),capture_frames=[1],fused=object(),scene_points=[[1],[2]],scene_colors=[[1],[2]],scene_target=[True,False],
      server=N(erase=lambda name:calls.append('erase'),applyChanges=lambda:None),specimen_marker_key='old')
  return n,calls
 def test_detach_then_delete_preserves_other_objects(self):
  a=PlanningScene();attached=AttachedCollisionObject();attached.link_name='left_tcp';attached.object.id=SPECIMEN;a.robot_state.attached_collision_objects=[attached]
  world=PlanningScene();world.world.collision_objects=[CollisionObject(id=SPECIMEN),CollisionObject(id='table')]
  remaining=PlanningScene();remaining.world.collision_objects=[CollisionObject(id='table')]
  n,calls=self.node([a,remaining]);SpecimenReset.reset_specimen(n)
  self.assertEqual(calls[0].robot_state.attached_collision_objects[0].object.operation,CollisionObject.REMOVE)
  self.assertFalse(calls[0].world.collision_objects)
  self.assertEqual([o.id for o in calls[1].world.collision_objects],[SPECIMEN])
  self.assertFalse(calls[1].robot_state.attached_collision_objects)
  self.assertEqual(n.scene_points,[[2]]);self.assertEqual(n.phase,'SPECIMEN_RESET')
 def test_absent_specimen_needs_no_apply(self):
  n,calls=self.node([PlanningScene(),PlanningScene(),PlanningScene()]);SpecimenReset.reset_specimen(n)
  self.assertEqual(calls,['clear','erase'])
 def test_explicit_reset_clears_release_journal_after_confirmed_scene_cleanup(self):
  n,calls=self.node([PlanningScene(),PlanningScene(),PlanningScene()])
  n.point_release_pending=True;n.recovery_required=True
  pending=n.a.output/'placement-release-pending.json';pending.write_text('{}')
  SpecimenReset.reset_specimen(n)
  self.assertFalse(n.point_release_pending);self.assertFalse(pending.exists())
  self.assertTrue(n.recovery_required)
 def test_active_motion_rejected_without_scene_change(self):
  n,calls=self.node([],True)
  with self.assertRaisesRegex(RuntimeError,'Stop active motion'):SpecimenReset.reset_specimen(n)
  self.assertFalse(calls)
if __name__=='__main__':unittest.main()
