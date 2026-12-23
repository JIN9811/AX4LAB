import threading
import json
from types import SimpleNamespace as NS
from concurrent.futures import Future
from moveit_msgs.msg import PlanningScene, CollisionObject, AttachedCollisionObject
from recovery_home import RecoveryHome

def interrupted(**state):
    worker=RecoveryHome()
    worker.lock=threading.RLock();worker.busy=False;worker.moving=False;worker.goal=None;worker.recovery_attempt_id=None
    worker.state=lambda:({'enabled':True,'gravity_ready':True,'tracking':{'left':False,'right':False},**state},{})
    worker.stop_event=threading.Event();worker.stop_event.set();worker.gate=threading.Event()
    worker.prepared_continuations={'old':'cached'};worker.recovery_required=True
    worker.attached_visual=('left_tcp',[[1,2,3]],[[1,1,1]]);worker.scene_has_payload=True
    worker.publish=lambda:None
    return worker

def test_reconcile_preserves_held_payload_and_clears_interruption_only():
    worker=interrupted();payload=worker.attached_visual
    result=worker.reconcile_interrupted(None,NS())
    assert result.success and not worker.recovery_required
    assert worker.attached_visual is payload and worker.scene_has_payload
    assert not worker.prepared_continuations and not worker.stop_event.is_set()
    assert worker.phase=='IDLE'

def test_reconcile_cannot_clear_hold_fault_or_live_motion():
    for state in ({'hold_requested':True},{'fault':'motor fault'},{'tracking':{'left':True}}, {'enabled':False}):
        worker=interrupted(**state)
        assert not worker.reconcile_interrupted(None,NS()).success
        assert worker.recovery_required and worker.prepared_continuations

def test_torque_off_can_clear_software_recovery_without_enabling_motors():
    worker=interrupted(enabled=False,released_sides=['left','right'],gravity_ready=False,hold_requested=True)
    check=worker.check_interrupted(None,NS())
    assert check.success and json.loads(check.message)['requires_rearm'] is False
    result=worker.reconcile_interrupted(None,NS())
    assert result.success and not worker.recovery_required
    assert not worker.state()[0]['enabled']
    assert worker.scene_has_payload

def pending_worker(tmp_path, *, attached=False, world=True):
    worker=interrupted();worker.a=NS(output=tmp_path);worker.point_release_pending=True
    (tmp_path/'placement-release-pending.json').write_text('{"side":"left","stage":"scale_place"}')
    scene=PlanningScene()
    if world:scene.world.collision_objects=[CollisionObject(id='grasp_search_specimen')]
    if attached:scene.robot_state.attached_collision_objects=[AttachedCollisionObject(object=CollisionObject(id='grasp_search_specimen'))]
    future=Future();future.set_result(NS(scene=scene));requests=[]
    worker.pick_scene=NS(wait_for_service=lambda **kw:True,call_async=lambda r:(requests.append(r),future)[1],remove_pending_request=lambda f:None)
    def wait(f,timeout,ignore_stop=False):
        assert ignore_stop and worker.stop_event.is_set()
        return f.result()
    worker.await_future=wait
    return worker,scene,requests

def test_recovery_finishes_acknowledged_release_without_deleting_world_specimen(tmp_path):
    worker,scene,requests=pending_worker(tmp_path)
    result=worker.check_interrupted(None,NS())
    assert result.success, result.message
    assert not worker.point_release_pending
    assert not (tmp_path/'placement-release-pending.json').exists()
    assert scene.world.collision_objects[0].id=='grasp_search_specimen'
    assert len(requests)==1
    assert json.loads(result.message)['requires_rearm'] is False
    assert worker.reconcile_interrupted(None,NS()).success

def test_uncertain_release_keeps_recovery_and_journal(tmp_path):
    for attached,world in ((True,False),(True,True),(False,False)):
        worker,scene,requests=pending_worker(tmp_path,attached=attached,world=world)
        assert not worker.check_interrupted(None,NS()).success
        assert worker.point_release_pending and worker.recovery_required
        assert (tmp_path/'placement-release-pending.json').exists()

def test_worker_restart_can_preserve_recovery_until_explicit_request(monkeypatch):
    worker=interrupted();worker.create_service=lambda *a,**k:None
    monkeypatch.setenv('REBOT_SEARCH_INHERITED_RECOVERY','Other arm moved during pick')
    worker.init_recovery_home(None)
    assert worker.phase=='RECOVERY_REQUIRED' and worker.recovery_required

def test_duplicate_home_cannot_clear_running_attempt():
    fake=NS(lock=threading.RLock(),busy=True,recovery_attempt_id='active',
            state=lambda *a:({'recovery':{'busy':True,'attempt_id':'active','phase':'READY','homing_allowed':True}},{}))
    response=RecoveryHome.recovery_home(fake,None,NS())
    assert not response.success
    assert fake.recovery_attempt_id=='active'

def test_failed_new_home_validation_rolls_back_only_its_tentative_attempt():
    def state(ready=False):
        if ready:raise RuntimeError('feedback stale')
        return {'recovery':{'busy':True,'attempt_id':'new','phase':'READY','homing_allowed':True}},{}
    fake=NS(lock=threading.RLock(),busy=False,recovery_attempt_id=None,state=state)
    response=RecoveryHome.recovery_home(fake,None,NS())
    assert not response.success
    assert fake.recovery_attempt_id is None
    assert not fake.busy
