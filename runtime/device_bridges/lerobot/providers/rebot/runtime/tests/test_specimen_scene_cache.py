from moveit_msgs.msg import PlanningScene, CollisionObject, AttachedCollisionObject
from geometry_msgs.msg import Pose
from shape_msgs.msg import SolidPrimitive, Mesh
from specimen_scene_cache import SpecimenSceneCache, compact_scene

ID='grasp_search_specimen'
def box():
    return CollisionObject(id=ID, primitives=[SolidPrimitive(type=1, dimensions=[.05]*3)], primitive_poses=[Pose()])
def diff():
    s=PlanningScene(is_diff=True);s.robot_state.is_diff=True;return s

def test_snapshot_discards_environment_and_tool_meshes():
    s=PlanningScene();s.world.collision_objects=[box(),CollisionObject(id='printer',meshes=[Mesh()])]
    s.robot_state.attached_collision_objects=[AttachedCollisionObject(object=CollisionObject(id='right_gripper_left_asset',meshes=[Mesh()]))]
    compact=compact_scene(s)
    assert [o.id for o in compact.world.collision_objects]==[ID]
    assert compact.robot_state.attached_collision_objects==[]
    c=SpecimenSceneCache();c.apply(compact)
    assert c.specimen()[0].id==ID and c.specimen()[1] is None
    assert not c.payload_ids

def test_move_attach_detach_remove_and_full_replacement():
    c=SpecimenSceneCache();s=PlanningScene();s.world.collision_objects=[box()];c.apply(s)
    move=diff();o=CollisionObject(id=ID,operation=CollisionObject.MOVE);o.pose.position.z=.3
    move.world.collision_objects=[o];c.apply(move)
    assert list(c.specimen()[0].primitives[0].dimensions)==[.05]*3
    assert c.specimen()[0].pose.position.z==.3
    attach=diff();attach.world.collision_objects=[CollisionObject(id=ID,operation=CollisionObject.REMOVE)]
    attach.robot_state.attached_collision_objects=[AttachedCollisionObject(link_name='right_tcp',object=box())];c.apply(attach)
    assert c.specimen()[1]=='right_tcp' and c.payload_ids=={ID}
    # Robot joint-only diff must not forget attachments.
    c.apply(diff());assert c.specimen()[1]=='right_tcp'
    detach=diff();detach.robot_state.attached_collision_objects=[AttachedCollisionObject(object=CollisionObject(id=ID,operation=CollisionObject.REMOVE))]
    detach.world.collision_objects=[box()];c.apply(detach)
    assert c.specimen()[1] is None and not c.payload_ids
    c.apply(PlanningScene());assert c.specimen()==(None,None)

def test_only_latest_other_payload_ids_are_retained():
    c=SpecimenSceneCache()
    for i in range(100):
        s=PlanningScene();s.robot_state.attached_collision_objects=[AttachedCollisionObject(object=CollisionObject(id=str(i),meshes=[Mesh()]))]
        c.apply(compact_scene(s))
    assert c.payload_ids=={'99'} and c.specimen()==(None,None)

def test_scene_with_only_joint_diff_has_no_retained_history():
    c=SpecimenSceneCache();s=PlanningScene();s.world.collision_objects=[box()];c.apply(s)
    original=c.world
    for _ in range(1000):c.apply(compact_scene(diff()))
    assert c.world is original and c.payload_ids==set()


def test_refresh_reuses_cached_scene_instead_of_requerying_environment():
    from specimen_reset import SpecimenReset
    from types import SimpleNamespace as N
    from threading import RLock
    import time
    calls=[]
    cache=SpecimenSceneCache();s=PlanningScene();s.world.collision_objects=[box()];cache.apply(s)
    n=N(lock=RLock(),specimen_cache_lock=RLock(),specimen_query_at=time.monotonic()+60,specimen_query=None,
        specimen_initialized=True,specimen_source=('same',),specimen_seen_source=('same',),
        specimen_cache=cache,busy=False,_pending_legacy_cloud=False,scene_points=[],scene_target=[],
        specimen_world=None,specimen_visual_key=None,
        update_attached_visual=lambda *a:calls.append('cloud'),draw_specimen_marker=lambda *a:calls.append('marker'))
    n._refresh_specimen_marker=lambda:SpecimenReset._refresh_specimen_marker(n)
    for _ in range(20):SpecimenReset.refresh_specimen_marker(n)
    assert calls==['cloud','marker'] and n.scene_has_payload is False


def test_display_callbacks_do_not_wait_for_command_lock():
    from specimen_reset import SpecimenReset
    from threading import Lock, RLock
    from types import SimpleNamespace as N
    from collections import deque
    held=Lock();held.acquire()
    n=N(lock=held,busy=False,specimen_cache_lock=RLock(),specimen_cache=SpecimenSceneCache(),
        specimen_query=None,specimen_updates=deque(maxlen=64))
    # A ROS response must remain able to run even while a command owns its lock.
    SpecimenReset.refresh_specimen_marker(n)
    scene=PlanningScene();scene.world.collision_objects=[box()]
    SpecimenReset.receive_specimen_scene(n,scene)
    assert n.specimen_cache.specimen()[0].id==ID
    held.release()
